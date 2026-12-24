#!/usr/bin/env python3
"""Compile the ASUS VPN config writers with stale DNS settings and mock NVRAM."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

ROUTER = Path(__file__).resolve().parents[2]


def snippet(file, first, stop):
    source = (ROUTER / file).read_text()
    start = source.index(first)
    return source[start:source.index(stop, start)]


code = r"""
#include <arpa/inet.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define is_routing_enabled() (mode != 1)
#define nvram_match(k,v) (mode == 2)
#define nvram_invmatch(k,v) 1
#define nvram_safe_get(k) (!strcmp(k, "lan_ipaddr") ? "192.168.50.1" : "1.1.1.1")
#define nvram_pf_get_int(prefix,k) 0
#define WG_KEY_SIZE 64
#define is_valid_ip(x) 1
#define is_valid_ip6(x) 0
#define _wg_server_get_endpoint(buf,len) "vpn.example"
#define strlcpy(d,s,n) snprintf(d,n,"%s",s)
#define strlcat(d,s,n) snprintf(d+strlen(d),n-strlen(d),"%s",s)
#define get_wan_dns_add_comma(buf,len) 1
#define ipsec_samba_prof_fill(x) ((void)0)
static int mode;
static char *routes;
static char *nvram_pf_safe_get(char *prefix, char *key) {
    if (!strcmp(key,"caips")) return routes;
    if (strcmp(key,"addr")) return "key";
    return *prefix=='s' ? "10.6.0.1/32,fd01::1/128" : "10.6.0.2/32,fd01::2/128";
}
"""
code += snippet("rc/rc.h", "#ifdef BT10\n#define bt10_adguard_enabled()", "\n#endif") + "\n#endif\n"
code += snippet("shared/shutils.h", "#define foreach_44(", "\n\n") + "\n"
code += snippet("rc/wireguard.c", "/* Split tunnel exports", "static void _wg_server_gen_conf(")
code += r"""
int main(int argc, char **argv) {
    mode = atoi(argv[1]);
    routes = argv[2];
    _wg_server_gen_client_conf("server","client",argv[3]);
    FILE *fp = stdout;
    int count;
    char *lanip = "192.168.51.1", *wan_dns = "9.9.9.9";
    struct { char dns1[32], dns2[32], nbios1[32]; } samba_prof = {
        "1.1.1.1", "8.8.8.8", "192.168.50.9"
    };
"""
code += snippet("rc/vpn.c", "//DNS Server", "//WINS Server")
code += snippet("rc/rc_ipsec.c", "ipsec_samba_prof_fill(p_tmp);", "rc = 1;")
code += snippet("rc/rc_ipsec.c", 'fprintf(fp, "  rightdns=', ";") + ";\n"
code += r"""
    printf("%s,%s,%s\n", samba_prof.dns1, samba_prof.dns2, samba_prof.nbios1);
}
"""

with TemporaryDirectory() as temp:
    exe = Path(temp) / "vpn"
    conf = exe.with_suffix(".conf")
    for bt10 in (True, False):
        subprocess.run(["cc", "-DBT10" if bt10 else "-UBT10", "-std=gnu11",
                        "-x", "c", "-", "-o", exe], input=code, text=True, check=True)
        for mode in (0, 1, 2):  # Gateway, AP, AiMesh node
            managed = bt10 and mode == 0
            for routes, extra in [
                ("0.0.0.0/0,::/0", ""),
                ("10.6.0.0/23,fd01::/127", ""),
                ("10.6.0.2/31,fd01::1/128", ",10.6.0.1/32"),
                ("192.168.50.0/24", ",10.6.0.1/32,fd01::1/128"),
            ]:
                output = subprocess.check_output([exe, str(mode), routes, conf], text=True)
                expected = ("ms-dns 192.168.51.1\n  rightdns=192.168.50.1\n192.168.50.1,,192.168.50.9\n"
                            if managed else "ms-dns 1.1.1.1\nms-dns 1.1.1.1\n  rightdns=9.9.9.9\n"
                            "1.1.1.1,8.8.8.8,192.168.50.9\n")
                assert output == expected, output
                lines = conf.read_text().splitlines()
                assert "Address = 10.6.0.2/32,fd01::2/128" in lines
                assert [s for s in lines if s.startswith("DNS")] == (
                    ["DNS = 10.6.0.1,fd01::1"] if managed else []), lines
                assert "AllowedIPs = " + routes + (extra if managed else "") in lines, lines
                conf.unlink()
print("PASS: PPTP, IPsec, WireGuard gateway, split tunnel, AP, AiMesh, non-BT10")

# Compile the server's push filtering loop with OpenVPN's own client parser.
ovpn = r"""
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <ctype.h>
#define MAX_PARMS 16
#define OPTION_PARM_SIZE 256
#define SIZE(a) (sizeof(a) / sizeof(*(a)))
#define D_PUSH_DEBUG 0
#define M_OPTERR 0
#define M_MSG_VIRT_OUT 0
#define msg(...) ((void)0)
#define gc_malloc(n,clear,gc) calloc(1,n)
#define streq(a,b) (strcmp(a,b) == 0)
struct gc_arena { int unused; };
struct push_entry { char *option; bool enable; struct push_entry *next; };
"""
ovpn += snippet("openvpn/src/openvpn/options.c", "static inline bool\nspace(",
                "static void\nbypass_doubledash")
ovpn += r"""
int main(int argc, char **argv) {
    struct gc_arena *gc = NULL;
    struct push_entry entry = { argv[1], true, NULL };
    struct { struct { struct { struct push_entry *head; } push_list; } options; } context, *c = &context;
    c->options.push_list.head = &entry;
"""
ovpn += snippet("openvpn/src/openvpn/push.c", "    /* Parse exactly as the client", "    in_addr_t addr = 0;")
ovpn += "return entry.enable ? 0 : 1;\n}\n"

with TemporaryDirectory() as temp:
    exe = Path(temp) / "filter"
    subprocess.run(["cc", "-std=gnu11", "-x", "c", "-", "-o", exe],
                   input=ovpn, text=True, check=True)
    for directive, remove in [
        ("dhcp-option DNS 4.4.4.4", True),
        ("dhcp-option   DNS 4.4.4.4", True),
        ("--dhcp-option\tDNS6 2001:db8::1", True),
        ("  'dhcp-option' \"DNS\" 9.9.9.9", True),
        ("dns server 0 address 192.0.2.53", True),
        ("--dns   'server' -2 address 2001:db8::53", True),
        ("dns server 0 transport DoH", True),
        ("dns search-domains test.example", False),
        ("dhcp-option WINS 192.168.10.99", False),
        ("dhcp-option DOMAIN test.example", False),
        ("route 192.168.30.2 255.255.255.255", False),
    ]:
        assert subprocess.run([exe, directive]).returncode == int(remove), directive
print("PASS: OpenVPN legacy DNS, DNS6 and dns server removed, WINS, DOMAIN and routes preserved")
