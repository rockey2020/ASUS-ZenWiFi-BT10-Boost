#!/usr/bin/env python3
"""Exercise the real ASUS DHCP generators with a host C compiler and mock NVRAM.

Run python3 test.py [path/to/dnsmasq] to optionally syntax-check the results.
No cross toolchain, network access, root or running dnsmasq is needed.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
RC = HERE.parents[2] / "rc"
DNSMASQ = None


def extract(file, signature, end="\n}\n"):
    # ASUS top-level function braces start in column zero.
    text = (RC / file).read_text()
    start = text.index(signature)
    return text[start:text.index(end, start) + len(end)]


def build(work, target, *flags):
    include = work / "generated.inc"
    include.write_text("".join([
        extract("rc.h", "#ifdef BT10\n#define bt10_adguard_enabled()", "\n#endif\n"),
        extract("services.c", "void write_static_leases(FILE *fp)"),
        extract("services.c", "#ifdef RTCONFIG_MULTILAN_CFG\nvoid start_dnsmasq("),
        extract("sdn.c", "static int _write_dhcp_reservation("),
        extract("sdn.c", "int write_dnsmasq_conf_sdn_ra_dhcp6_range("),
        extract("sdn.c", "static int _gen_sdn_dnsmasq_conf("),
    ]))
    binary = work / target
    subprocess.run(["cc", "-std=gnu11", "-Werror=implicit-function-declaration", *flags,
                    "-I", work, HERE / "fixture.c", "-o", binary], check=True)
    return binary


class DHCP(unittest.TestCase):
    def test_factory_lan(self):
        """Compile the real default tables, certificate arguments and defip reset code."""
        defaults = (RC.parent / "shared/defaults.c").read_text()
        header = (RC.parent / "shared/shared.h").read_text()
        prefix = header.rindex("#ifdef", 0, header.index("#define DEFIP_LAN_PREFIX"))
        source = header[prefix:header.index("#define GENCERT_SH(")]
        source += """
#include <stdio.h>
#include <string.h>
static int defip;
#define nvram_contains_word(k,v) (defip && !strcmp(k,"rc_support") && !strcmp(v,"defip"))
#define nvram_set(k,v) printf("%s=%s\\n", k, v)
static const char *cert[] = {DEFAULT_LAN_IP_PARM};
static const struct { const char *key, *value; int meta[5]; } table[] = {
"""
        for key in ("lan_ipaddr", "dhcp_start"):
            pos = defaults.index('{ "' + key + '",')
            block = defaults[defaults.rindex("#if", 0, pos):defaults.index("#endif", pos)+6]
            source += re.sub(r"\bCKN_\w+", "0", block) + "\n"
        source += "};\n" + extract("init.c", "void\nrestore_defaults_lan(")
        source += """
int main(void) {
    for (size_t i = 0; i < sizeof(table)/sizeof(table[0]); i++)
        nvram_set(table[i].key, table[i].value);
    printf("%s %s\\n", cert[0], cert[1]);
    restore_defaults_lan(1); /* No defip, no overrides. */
    defip = 1;
    restore_defaults_lan(0); /* Normal boot must not overwrite an existing LAN. */
    puts("reset");
    restore_defaults_lan(1);
}
"""
        def values(net):
            return [f"{key}=192.168.{net}.{host}" for key, host in (
                ("lan_ipaddr", 1), ("lan_ipaddr_rt", 1), ("dhcp_start", 2), ("dhcp_end", 254))]

        lan50 = ["-DRTCONFIG_ALL_DEF_LAN50", "-DRTCONFIG_HND_ROUTER_AX"]
        for flags, net in [(["-DBT10", *lan50], 123), (lan50, 50), ([], 1),
                           (["-DRTCONFIG_WIFI_SON"], 72)]:
            with self.subTest(net=net), tempfile.TemporaryDirectory() as tmp:
                binary = Path(tmp) / "defaults"
                subprocess.run(["cc", *flags, "-x", "c", "-", "-o", binary],
                               input=source, text=True, check=True)
                output = subprocess.check_output([binary], text=True).splitlines()
                self.assertEqual(output, values(net) + [f"-L 192.168.{net}.1", "reset"]
                                 + values(123 if net == 123 else 50))

    def test_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bt10 = build(root, "bt10", "-DBT10")
            privacy = build(root, "bt10-stubby", "-DBT10", "-DRTCONFIG_DNSPRIVACY")
            legacy = build(root, "legacy", "-DRTCONFIG_DNSPRIVACY")
            for binary, mode in [(bt10, "router"), (bt10, "no-dhcp4"), (bt10, "node"),
                                 (bt10, "ap"), (privacy, "router"), (legacy, "router")]:
                with self.subTest(model=binary.name, mode=mode):
                    work = root / (binary.name + "-" + mode)
                    work.mkdir()
                    active = binary != legacy and mode in ("router", "no-dhcp4")
                    result = subprocess.check_output([binary, mode], cwd=work, text=True)
                    self.assertEqual(result.strip(), str(int(active)))
                    if mode == "ap":
                        self.assertFalse((work / "dnsmasq.conf").exists())
                        continue
                    for guest in (False, True):
                        path = work / ("dnsmasq-1.conf" if guest else "dnsmasq.conf")
                        self.check_config(path, guest, active, mode != "no-dhcp4")

    def check_config(self, path, guest, active, dhcp4):
        text = path.read_text()
        lines = text.splitlines()
        tag, iface, subnet, lease, gateway = (("br1", "br1", 20, 7200, 1) if guest
                                              else ("lan", "br0", 10, 3600, 2))
        net = f"192.168.{subnet}"
        self.assertIn(f"dhcp-range={tag},::,constructor:{iface},ra-stateless,64,600", lines)
        self.assertIn("enable-ra", lines)
        self.assertIn("dhcp-script=/sbin/dhcpc_lease", lines)
        self.assertIn("dhcp-authoritative", lines)
        self.assertEqual(f"dhcp-option={tag},44,{net}.3" in lines, guest or dhcp4)
        if guest:
            self.assertIn("dhcp-leasefile=/var/lib/misc/dnsmasq-1.leases", lines)
        self.assertEqual(f"dhcp-range={tag},{net}.4,{net}.254,255.255.255.0,{lease}s" in lines, dhcp4)
        self.assertEqual(f"dhcp-option={tag},3,{net}.{gateway}" in lines, dhcp4)
        for offset, name in enumerate(("tv", "bridge") if guest else ("desktop", "tablet")):
            mac = f"00:11:22:33:44:0{(3 if guest else 1) + offset}"
            self.assertIn(f"dhcp-host={mac},set:{mac},{name},{net}.{20 + offset}", lines)
        if active:
            self.assertIn("port=0", lines)
            self.assertNotRegex(text, r"198\.51\.100\.|2001:db8:|172\.26\.23\.3|servers-file=|dnssec|address=/")
            options = [line for line in lines if re.match(r"dhcp-option=.*?,(6|option6:23),", line)]
            expected = [f"dhcp-option={iface},option6:23,[fe80::]"]
            if dhcp4:
                expected.append(f"dhcp-option={tag},6,{net}.1")
            self.assertCountEqual(options, expected)
            if DNSMASQ:
                subprocess.run([DNSMASQ, "--test", "-C", path], check=True)
        else:
            self.assertNotIn("port=0", lines)
            self.assertIn("servers-file=/tmp/resolv.dnsmasq", lines)
            self.assertIn(f"dhcp-option={tag},6,198.51.100.1,198.51.100.2", text)
            self.assertIn(f"dhcp-option={tag},option6:23,[2001:db8::1]", lines)
            self.assertIn(",6,198.51.100.8", text)
            self.assertIn(",option6:23,2001:db8::8", text)


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sys.exit(__doc__)
    if len(sys.argv) == 2:
        DNSMASQ = Path(sys.argv.pop()).resolve(strict=True)
    unittest.main()
