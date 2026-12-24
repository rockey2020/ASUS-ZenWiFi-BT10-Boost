#!/usr/bin/env python3
"""Exercise ASUS failback with two isolated WAN peers. Requires iproute2 and ping."""
from contextlib import ExitStack
import os
from pathlib import Path
import subprocess as sp
import sys
import tempfile

sys.dont_write_bytecode = True
from network import peer, run

RC = Path(__file__).resolve().parents[2] / "rc"


def compile_probe(tmp):
    source = (RC / "wanduck.c").read_text()
    routes = (RC / "interface.c").read_text()
    code = """
#include <arpa/inet.h>
#include <errno.h>
#include <net/if.h>
#include <ifaddrs.h>
#include <net/route.h>
#include <netdb.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>
#define RTCONFIG_DUALWAN
#define _dprintf(...) ((void)0)
#define sin_addr(s) (((struct sockaddr_in *)(s))->sin_addr)
#define WAN_STATE_CONNECTED 2
#define CONNED 1
#define DISCONN 0
#define strlcpy(d,s,n) snprintf(d,n,"%s",s)
#define wan_primary_ifunit() 1
#define bt10_adguard_enabled() managed
#define get_wan_ifname(unit) ((unit) ? "wan1" : getenv("CANDIDATE"))
#define nvram_safe_get(key) getenv("TARGET")
#define nvram_pf_safe_get(prefix,key) getenv("GATEWAY")
#define eval(...) execute((char *[]){ __VA_ARGS__, NULL })
static int managed, dnsprobe_enable, wandog_enable, current_state[]={2,2};
static const char *_getifaddr(const char *name, int family, int flags, char *buf, int size) {
    struct ifaddrs *list, *p;
    const char *result = NULL;
    if (getifaddrs(&list)) return NULL;
    for (p = list; p; p = p->ifa_next) {
        if (p->ifa_addr && p->ifa_addr->sa_family == family && !strcmp(name, p->ifa_name)) {
            result = inet_ntop(family, &sin_addr(p->ifa_addr), buf, size);
            break;
        }
    }
    freeifaddrs(list);
    return result;
}
static int do_dns_detect(int unit) {
    if (managed) abort();  /* Shared DNS success must never select a WAN. */
    return 1;
}
static int execute(char **argv) {
    int status;
    if (strcmp(argv[0],"ip") && (strcmp(argv[0],"ping") || strcmp(argv[4],"-I") || strcmp(argv[5],"wan0")))
        abort();
    pid_t pid = fork();
    if (!pid) { execvp(argv[0],argv); _exit(127); }
    if (pid < 0 || waitpid(pid,&status,0) != pid || !WIFEXITED(status))
        abort();
    return WEXITSTATUS(status);
}
"""
    code += routes[routes.index("static int route_manip("):routes.index("/* configure loopback interface */")]
    code += source[source.index("int op_resolve("):source.index("int switch_backup_line(")] + "\n#endif\n"
    code += """
int main(int argc, char *argv[]) {
    managed = atoi(argv[1]);
    dnsprobe_enable = atoi(argv[2]);
    wandog_enable = atoi(argv[3]);
    return detect_backup_internet(0) == CONNED ? 0 : 1;
}
"""
    run("cc", "-std=gnu11", "-Werror=implicit-function-declaration", "-x", "c",
        "-", "-o", tmp / "probe", input=code)


def check(tmp, expected, *, target="", candidate="wan0", gateway="192.168.10.2",
          managed=True, dns=True, ping=False):
    env = dict(os.environ, TARGET=target, CANDIDATE=candidate, GATEWAY=gateway)
    def routes():
        return (sp.check_output(["ip", "-4", "route", "show", "table", "all"]),
                sp.check_output(["ip", "-4", "rule"]))
    before = routes()
    result = sp.run([tmp / "probe", str(int(managed)), str(int(dns)), str(int(ping))],
                    env=env, timeout=6, stdout=sp.PIPE, stderr=sp.STDOUT)
    assert result.returncode == (0 if expected else 1), (candidate, expected, result)
    assert routes() == before, "probe changed persistent routes"


def main():
    with ExitStack() as stack:
        tmp = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        compile_probe(tmp)
        run("ip", "link", "set", "lo", "up")
        candidate = peer(stack, "wan0", 10)
        active = peer(stack, "wan1", 20)
        run("sysctl", "-qw", "net.ipv4.conf.wan0.rp_filter=1")
        run("ip", "route", "add", "default", "via", "192.168.20.2", "dev", "wan1")
        # Both the normal route and the shared DNS result indicate success.
        run(*active, "ip", "addr", "add", "1.1.1.1/32", "dev", "lo")
        run("ping", "-c1", "-w2", "1.1.1.1", stdout=sp.DEVNULL)
        check(tmp, True, managed=False)
        check(tmp, True, dns=False)  # Disabled health checks use ASUS link state.
        check(tmp, False)
        run("ip", "route", "add", "1.1.1.1/32", "via", "192.168.20.2", "dev", "wan1")
        check(tmp, False)  # A conflicting active-WAN host route cannot satisfy ping.
        run("ip", "route", "del", "1.1.1.1/32", "via", "192.168.20.2", "dev", "wan1")
        check(tmp, False, candidate="wan1")
        check(tmp, False, candidate="missing")
        check(tmp, False, gateway="invalid")
        check(tmp, False, target="192.168.10.2")  # Ignore stale, disabled ping setting.
        check(tmp, True, target="192.168.10.2", ping=True)
        check(tmp, False, target="0.0.0.0", ping=True)
        run(*candidate, "ip", "addr", "add", "1.1.1.1/32", "dev", "lo")
        check(tmp, True)  # Only now can the candidate reply.
        check(tmp, True, ping=True)
        run("ip", "route", "add", "1.1.1.1/32", "via", "192.168.10.2", "dev", "wan0")
        check(tmp, True)  # An existing candidate route must survive.
        print("PASS: active WAN alone cannot trigger failback, recovery and route cleanup verified")


if __name__ == "__main__":
    if len(sys.argv) == 1:
        run("unshare", "-Urn", sys.executable, "-B", __file__, str(os.stat("/proc/self/ns/net").st_ino))
    elif len(sys.argv) == 2 and int(sys.argv[1]) != os.stat("/proc/self/ns/net").st_ino:
        main()
    else:
        sys.exit("Run without arguments to create a private network namespace")
