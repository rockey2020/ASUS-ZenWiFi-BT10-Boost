#!/usr/bin/env python3
"""Linux-only DNS integration test. All network changes run in disposable namespaces."""
from contextlib import ExitStack
from pathlib import Path
import os
import http.client
import re
import socket
import subprocess as sp
import sys
import tempfile
import time

sys.dont_write_bytecode = True
from smoke import installed_filters, mock_downloads, resolve

HERE = Path(__file__).resolve().parent
RC = HERE.parents[1] / "rc"


def run(*args, **kwargs):
    return sp.run(args, check=True, text=True, **kwargs)


def compile_fixture(work, arm_cc=None):
    # Use the production listener and firewall functions with a minimal rc API.
    service = (RC / "bt10_adguard.c").read_text()
    fw = (RC / "firewall.c").read_text()
    code = """
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <net/if.h>
#include <unistd.h>
#include <syslog.h>
#include <sys/wait.h>
#define RTCONFIG_IPV6
#define BT10
#define RTCONFIG_WIREGUARD
#define RTCONFIG_OPENVPN
#define RTCONFIG_ACCEL_PPTPD
#define RTCONFIG_IPSEC_SERVER
#define RTCONFIG_INSTANT_GUARD
#define MTLAN_MAXINUM 4
typedef struct { int enable; struct { char ifname[IFNAMSIZ]; } nw_t; } MTLAN_T;
static MTLAN_T nets[] = {{1, {"br0"}}, {1, {"br52"}}, {0, {"br101"}}, {1, {"br+"}}};
#define INIT_MTLAN(s) nets
#define FREE_MTLAN(p) ((void)0)
#define get_mtlan(p, n) (*(n) = 4)
static int nvram_get_int(const char *key) {
    const char *role = getenv("IPSEC_ROLE");
    if (!strcmp(key, "ipsec_server_enable")) return !role || !strcmp(role, "server");
    if (!strcmp(key, "ipsec_ig_enable")) return role && !strcmp(role, "ig");
    if (!strcmp(key, "ipsec_client_enable")) return role && !strcmp(role, "client");
    return 1;
}
static const char *nvram_safe_get(const char *k) {
    if (!strcmp(k, "lan_ifname")) return getenv("TEST_LAN") ?: "br0";
    if (!strcmp(k, "lan_ipaddr")) return "192.168.10.1";
    if (!strcmp(k, "ipv6_rtr_addr")) return "fd00:10::1";
    return "";
}
#define bt10_adguard_enabled() 1
#define eval(bin, ...) apply((char *[]){"ip6tables-nft", __VA_ARGS__, NULL})
static int apply(char **cmd) {
    int status;
    pid_t pid = fork();
    if (!pid) { execvp(cmd[0], cmd); _exit(1); }
    return pid < 0 || waitpid(pid, &status, 0) < 0 || status;
}
"""
    header = (RC / "rc.h").read_text()
    consts = header[header.index("#define BT10_AGH_GID"):header.index("extern int bt10_dns_interfaces")]
    if arm_cc:
        code = code.replace('"ip6tables-nft"', '"ip6tables"')
    else:
        # unshare -Urn maps a single group. These client tests use it for AGH.
        # The ARM guest fixture runs the unmodified service GID and launcher.
        consts = re.sub(r"(BT10_AGH_GID )\d+", r"\g<1>0", consts)
    code += consts
    code += (RC / "bt10_doh.h").read_text()
    code += service[service.index("#include <arpa"):service.index("static int current_listeners")]
    code += fw[fw.index("#ifdef BT10\n/* Install last with -I"):fw.index("#ifdef RTCONFIG_REDIRECT_DNAME\nvoid redirect_nat_setting(")]
    code += """
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--filter6")) {
        bt10_dns_filter(stdout, 1);
        return 0;
    }
    char hosts[4096];
    if (listeners(hosts, sizeof(hosts))) return 1;
    puts(hosts);
    bt10_dns_nat(stdout);
    puts("FILTER");
    bt10_dns_filter(stdout, 0);
    bt10_dns_nat6();
}
"""
    if arm_cc:
        code = code.replace("int main(int argc, char **argv) {", """
#define AGH_CREDENTIAL_DIR "/jffs/bt10-adguard"
static int f_read_string(const char *name, char *s, int n) {
    FILE *fp = fopen(name,"r");
    if (!fp) return -1;
    int len = fread(s, 1, n-1, fp);
    s[len] = 0;
    fclose(fp);
    return len;
}
int bt10_adguard_exec(void);
int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "--launch")) {
        FILE *state = fopen(BINDINGS,"w");
        if (!state || fputs("D[127.0.0.1]",state)<0 || fclose(state)) return 1;
        return bt10_adguard_exec();
    }
""")
        code += service[service.index("int bt10_adguard_exec(void)"):service.index("void start_bt10_adguard(void)")]
    run(arm_cc or "cc", "-x", "c", "-", "-o", work / "rules", input=code)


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


def main(binary, original_netns, share):
    if os.stat("/proc/self/ns/net").st_ino == int(original_netns):
        raise RuntimeError("refusing to run outside an isolated network namespace")
    with tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
        work = Path(tmp)
        os.environ["XTABLES_LOCKFILE"] = str(work / "xtables.lock")
        compile_fixture(work)
        for role in ("server", "ig", "client", "off"):
            result = sp.check_output([work / "rules", "--filter6"], text=True,
                                     env=dict(os.environ, IPSEC_ROLE=role))
            assert ("--pol ipsec" in result) == (role in ("server", "ig")), role
        run("ip", "link", "set", "lo", "up")
        lan = peer(stack, "br0", 10)
        guest = peer(stack, "br52", 20)
        wan = peer(stack, "br101", 30)
        wg = peer(stack, "wgs1", 40)
        pptp = peer(stack, "pptp10", 50)
        ovpn = peer(stack, "tun21", 60)
        run("ip", "addr", "add", "10.6.0.1/32", "dev", "wgs1")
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
        rules6 = sp.check_output([work / "rules", "--filter6"], text=True)
        for lines in (rules, rules6):
            assert [line for line in lines.splitlines() if "--dport 17300 " in line] == [
                "-I INPUT -p tcp --dport 17300 -j DROP",
                "-I INPUT -i lo -p tcp --dport 17300 -j ACCEPT",
                "-I INPUT -i br0 -p tcp --dport 17300 -j ACCEPT",
            ]
        for name in ("", "br", "br+", "br0 -j ACCEPT", "eth0", "br" + "1"*14, "br7"):
            extra = sp.check_output([work / "rules", "--filter6"], text=True, env=dict(os.environ, TEST_LAN=name))
            accepts = [s for s in extra.splitlines() if "--dport 17300 -j ACCEPT" in s and "-i lo " not in s]
            assert accepts == (["-I INPUT -i br7 -p tcp --dport 17300 -j ACCEPT"] if name == "br7" else []), name
        run("iptables-nft-restore", input="*filter\n" + rules + "COMMIT\n")
        run("ip6tables-nft-restore", input="*filter\n" + rules6 + "COMMIT\n")
        run("iptables-nft-restore", input="*nat\n" + nat + "COMMIT\n")

        template = (Path(share) / "AdGuardHome.yaml").read_text()
        config = work / "AdGuardHome.yaml"
        template = template.replace("bind_hosts: [127.0.0.1]", "bind_hosts: " + hosts)
        config.write_text(mock_downloads(work, template))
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

        for addr in ("127.0.0.1", "::1"):
            with socket.create_connection((addr,17300), timeout=2):
                pass
        for ns, subnet in [(lan, 10), (guest, 20)]:
            run(*ns, sys.executable, "-B", __file__, "probe", str(subnet))
        for ns, role in [(wg, "wg"), (pptp, "pptp"), (ovpn, "ovpn")]:
            run(*ns, sys.executable, "-B", __file__, "probe", role)
        run(*wan, sys.executable, "-B", __file__, "probe", "wan")
        agh.terminate()
        agh.wait(timeout=10)
        run(*lan, sys.executable, "-B", __file__, "probe", "offline")
        test_forward_filter(lan, guest)
        print("PASS: LAN, guest, WireGuard, OpenVPN, PPTP IPv4, IPv6 where available, TCP/UDP, direct and custom DNS, WAN denied, "
              "fail closed, no forwarding of 53/853 without NAT")


def probe(group):
    if group == "forward":
        return forward_probe()
    if group in ("wan", "20", "wg", "pptp", "ovpn"):
        subnet = dict(wan=30, wg=40, pptp=50, ovpn=60).get(group, 20)
        # Include another local interface's address. Destination-only checks
        # must not let a guest reach the panel by addressing the main LAN IP.
        for addr in (f"192.168.{subnet}.1", f"fd00:{subnet}::1", "192.168.10.1", "fd00:10::1"):
            try:
                with socket.create_connection((addr,17300), timeout=.6):
                    raise AssertionError(f"panel reachable on {group} at {addr}")
            except TimeoutError:
                pass
        print("PASS native panel blocked on ingress, IPv4 and IPv6", group)
    if group == "10":
        subnet = group
        for addr in (f"192.168.{subnet}.1", f"fd00:{subnet}::1"):
            for path, expected in (("/login.html",200), ("/control/status",401)):
                conn = http.client.HTTPConnection(addr,17300,timeout=5)
                try:
                    conn.request("GET",path)
                    assert conn.getresponse().status == expected, (addr, path)
                finally:
                    conn.close()
        print("PASS native panel, login required, IPv4 and IPv6", group)
    for tcp in (False, True):
        if group in ("wg", "pptp", "ovpn"):
            endpoints = {"wg": ["10.6.0.1", "fd00:40::1", "2001:db8::53"],
                         "pptp": ["192.168.10.1"],
                         "ovpn": ["192.168.60.1", "fd00:60::1", "2001:db8::53"]}
            for addr in endpoints[group] + ["192.168.30.2"]:
                assert resolve(addr, 53, tcp, "doubleclick.net") == "0.0.0.0", (group, addr, tcp)
        elif group in ("wan", "offline"):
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
        with installed_filters() as share:
            run("unshare", "-Urn", sys.executable, "-B", "-c",
                "from network import main; import sys; main(*sys.argv[1:])",
                Path(sys.argv[1]).resolve(strict=True), str(os.stat("/proc/self/ns/net").st_ino),
                share, cwd=HERE)
    else:
        sys.exit(f"Usage: {sys.argv[0]} /path/to/AdGuardHome")
