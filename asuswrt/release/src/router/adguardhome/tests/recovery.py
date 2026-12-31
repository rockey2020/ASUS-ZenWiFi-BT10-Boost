#!/usr/bin/env python3
"""Offline cold-start tests for the BT10 AdGuard Home preference files."""
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess as sp
import sys
import tempfile

from managed import api, PACKAGE, RC
from smoke import LOCAL, resolve, udp_ports
from subscriptions import wait_for


def test(binary, root):
    store = root / "private"
    store.mkdir(mode=0o700)
    primary = store / "settings.yaml"
    backup = store / "settings.yaml.bak"
    damaged = store / "settings.yaml.bad"
    credentials = store / "credentials"
    credentials.write_bytes(b"independent account record")
    credentials.chmod(0o600)
    share = Path(os.environ.get("BT10_AGH_SHARE", PACKAGE))
    template = (share / "AdGuardHome.yaml").read_text()
    # Model a username already rotated by rc. Fallback must retain this login.
    template = template.replace("name: 'admin'", "name: 'owner'")
    helper = root / "transform"
    sp.run(["cc", "-I", RC, "-x", "c", "-", "-o", helper], check=True, input=b"""
#include <stdio.h>
#include <string.h>
#include "bt10_doh.h"
int main(void) {
    char buf[4096] = {0};
    if (!fread(buf, 1, sizeof(buf)-1, stdin) || bt10_doh_proxy_config(buf, sizeof(buf))) return 1;
    return fputs(buf, stdout) < 0;
}
""")
    stamped = sp.check_output([helper], input=template, text=True)

    def put(path, data):
        path.write_bytes(data)
        path.chmod(0o600)

    def files():
        return {p.name: (p.stat().st_ino, p.stat().st_mtime_ns, p.read_bytes())
                for p in store.iterdir() if p.is_file()}

    @contextmanager
    def launch(proxy=False, warning="", reject=False):
        with tempfile.TemporaryDirectory(dir=root) as ram, tempfile.TemporaryFile(mode="w+") as log:
            config = Path(ram) / "AdGuardHome.yaml"
            config.write_text(stamped if proxy else template)
            env = dict(os.environ, BT10_AGH_DIR=str(store), BT10_AGH_PROXY=str(int(proxy)),
                       BT10_AGH_CLOCK=str(root / "no-clock"))
            cmd = [binary, "-w", ram, "-c", config, "--no-check-update"]
            with sp.Popen(cmd, env=env, stdout=log, stderr=log) as proc:
                try:
                    if reject:
                        assert proc.wait(timeout=15) == 1
                        yield
                    else:
                        def ready():
                            assert proc.poll() is None, "AdGuard Home exited during recovery"
                            if 53 not in udp_ports(proc.pid):
                                return False
                            try:
                                api("/control/status", status=(401,))
                                return True
                            except ConnectionRefusedError:
                                return False
                        wait_for(ready)
                        token = api("/control/login", {"name": "owner", "password": "admin"})

                        def control(path, body=None, **kwargs):
                            return api("/control/" + path, body, token, **kwargs)
                        wait_for(lambda: control("status")["running"])
                        assert resolve(LOCAL, 53, False, "localhost") == LOCAL
                        assert resolve(LOCAL, 53, True, "localhost") == LOCAL
                        yield control
                        assert proc.poll() is None
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except sp.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    log.seek(0)
                    output = log.read()
                    assert "PRIVATE-MARKER" not in output
                    assert warning in output, output[-1800:]
                    assert credentials.read_bytes() == b"independent account record"

    direct = ["https://dns.example.org/dns-query"]
    rules = ["||blocked.example.org^"]
    cases = (b"", b"dns: [", b"filters: []\n")
    for bad in cases:
        put(primary, bad)
        with launch(warning="using managed defaults") as control:
            assert len(control("filtering/status")["filters"]) == 5
            assert len(control("dns_info")["upstream_dns"]) == 3
        assert damaged.read_bytes() == bad and damaged.stat().st_mode & 0o077 == 0
        before = files()
        for _ in range(2):
            with launch() as control:
                assert not control("filtering/status")["user_rules"]
            assert files() == before
    print("PASS empty, truncated and missing dns, nine cold starts, retained account, TCP/UDP 53", flush=True)

    with launch() as control:
        control("filtering/set_rules", {"rules": rules})
        control("dns_config", {"upstream_dns": direct})
    original = primary.read_bytes()
    assert backup.read_bytes() == original
    for path in (primary, backup):
        assert path.stat().st_mode & 0o077 == 0
        assert all(s not in path.read_text() for s in ("password:", "bind_hosts:", "users:", "sdns://"))

    # An R31 upgrade has no backup yet. Rebuild it only after DNS starts.
    backup.unlink()
    with launch() as control:
        assert control("dns_info")["upstream_dns"] == direct
        wait_for(backup.exists)
    assert backup.read_bytes() == original
    before = files()
    with launch() as control:
        control("filtering/set_rules", {"rules": rules})
    assert files() == before
    print("PASS R31 migration, private snapshots, unchanged settings avoid flash writes", flush=True)

    # A failed typed decode must not partially apply fields to the next attempt.
    def changed(old, new):
        assert old in original
        return original.replace(old, new, 1)

    typed = changed(b"ratelimit: 0", b"ratelimit: PRIVATE-MARKER")
    broken_url = changed(direct[0].encode(), b"https://")
    wrong_ttl = changed(b"cache_ttl_min: 0", b"cache_ttl_min: 120").replace(
        b"cache_ttl_max: 86400", b"cache_ttl_max: 30")
    truncated = original[:original.index(b"whitelist_filters:")]
    empty_dns = original[:original.index(b"\ndns:")] + b"\ndns: {}" + original[original.index(b"\nfiltering:"):]
    for bad in (*cases, typed, b"dns: {}\nclients: null\n", truncated, empty_dns,
                broken_url, changed(b"1.1.1.1", b"PRIVATE-MARKER"), wrong_ttl,
                changed(b"blocking_mode: default", b"blocking_mode: custom_ip")):
        put(primary, bad)
        with launch(warning="recovered from backup") as control:
            assert control("dns_info")["upstream_dns"] == direct
            assert control("filtering/status")["user_rules"] == rules
            wait_for(lambda: resolve(LOCAL, 53, False, "blocked.example.org") == "0.0.0.0")
            wait_for(primary.exists)
        assert damaged.read_bytes() == bad
        assert primary.read_bytes() == backup.read_bytes() == original
    print("PASS damaged preferences restore upstream and actual DNS filtering without exposing values", flush=True)

    # A busy listener is an operational failure. Leave both files untouched.
    before = files()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as busy:
        busy.bind((LOCAL, 53))
        with launch(reject=True, warning="address already in use"):
            pass
    assert files() == before
    print("PASS valid YAML truncation, invalid DNS values, port conflict leaves files intact", flush=True)

    # Proxy mode hides the direct upstreams. Never promote an invalid one.
    put(primary, broken_url)
    with launch(proxy=True, warning="recovered from backup") as control:
        assert control("filtering/status")["user_rules"] == rules
        info = control("dns_info")
        assert len(info["upstream_dns"]) == 3 and all(v.startswith("sdns://") for v in info["upstream_dns"])
        assert info["bootstrap_dns"] == ["127.0.0.1:17900"] and not info["fallback_dns"]
        control("dns_config", {"upstream_dns": direct}, status=(409,))
        control("test_upstream_dns", {"upstream_dns": direct}, status=(409,))
        rules.append("||more.example.org^")
        control("filtering/set_rules", {"rules": rules})
    assert primary.read_bytes() == backup.read_bytes()
    assert b"sdns://" not in primary.read_bytes() and b"127.0.0.1:17900" not in primary.read_bytes()
    primary.unlink()
    with launch(warning="recovered from backup") as control:
        assert control("dns_info")["upstream_dns"] == direct
        assert control("filtering/status")["user_rules"] == rules
    print("PASS proxy recovery, blocked bypass, filter edit, direct settings after lost primary", flush=True)

    put(primary, typed)
    put(backup, b"filters: []\n")
    with launch(proxy=True, warning="using managed defaults") as control:
        assert all(v.startswith("sdns://") for v in control("dns_info")["upstream_dns"])
        assert len(control("filtering/status")["filters"]) == 5
    assert damaged.read_bytes() == typed
    damaged.unlink()
    damaged.mkdir()
    put(primary, typed)
    with launch(warning="saving disabled") as control:
        control("filtering/set_rules", {"rules": rules})
    assert primary.read_bytes() == typed and backup.read_bytes() == b"filters: []\n"
    primary.unlink()
    primary.symlink_to(credentials)
    with launch(reject=True, warning="unsafe BT10 settings file"):
        pass
    assert primary.is_symlink()
    print("PASS two bad files, failed quarantine, unsafe file rejected without data loss", flush=True)


if __name__ == "__main__":
    if len(sys.argv) == 2:
        sp.run(["unshare", "-Urn", sys.executable, "-B", __file__,
                str(Path(sys.argv[1]).resolve(strict=True)), str(os.stat("/proc/self/ns/net").st_ino)],
               check=True)
    else:
        assert len(sys.argv) == 3 and os.stat("/proc/self/ns/net").st_ino != int(sys.argv[2])
        sp.run(["ip", "link", "set", "lo", "up"], check=True)
        with tempfile.TemporaryDirectory() as tmp:
            test(sys.argv[1], Path(tmp))
