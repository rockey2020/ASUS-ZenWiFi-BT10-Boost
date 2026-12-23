#!/usr/bin/env python3
"""Exercise real AGH filter downloads, DNS and flash settings without WAN or real time changes."""
from collections import Counter
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import re
import socketserver
import subprocess as sp
import sys
import tempfile
import threading
import time

from managed import api
from smoke import ANSWER, FILTER_DOMAINS, LOCAL, NAME, PACKAGE, Upstream, resolve


def wait_for(condition, timeout=20):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return
        time.sleep(.2)
    raise AssertionError(f"timeout waiting for {condition}")


def test(binary, root):
    hits = Counter()
    failing = {21, 33}
    empty = {48}

    class Source(BaseHTTPRequestHandler):
        def do_GET(self):
            ident = int(re.fullmatch(r"/filter_(\d+).txt", self.path)[1])
            hits[ident] += 1
            if ident in failing:
                self.send_error(503)
                return
            body = b"! empty\n" if ident in empty else f"||ad-{ident}.example.org^\n".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    store, ram = root / "flash", root / "ram"
    ready = ram / "clock-ready"
    cache = ram / "data/filters"
    template = (PACKAGE / "AdGuardHome.yaml").read_text()
    source = ThreadingHTTPServer((LOCAL, 0), Source)
    base = f"http://{LOCAL}:{source.server_port}"
    template = template.replace("https://adguardteam.github.io/HostlistsRegistry/assets", base)
    # Simulate a saved high ID and an old allowlist/blocklist ID collision.
    template += f"""
whitelist_filters:
  - enabled: false
    id: 4000000000
    name: saved
    url: {base}/filter_77.txt
  - enabled: false
    id: 21
    name: duplicate
    url: {base}/filter_66.txt
"""
    upstream = socketserver.UDPServer((LOCAL, 0), Upstream)
    upstream.queries = []
    template = re.sub(r"^  upstream_dns: .*", f'  upstream_dns: ["{LOCAL}:{upstream.server_address[1]}"]',
                      template, flags=re.M)
    for server in (source, upstream):
        threading.Thread(target=server.serve_forever, daemon=True).start()

    @contextmanager
    def launch():
        ram.mkdir(exist_ok=True)
        config = ram / "AdGuardHome.yaml"
        config.write_text(template)
        env = dict(os.environ, BT10_AGH_DIR=str(store), BT10_AGH_CLOCK=str(ready),
                   BT10_AGH_PROXY="0")
        with sp.Popen([binary, "-w", ram, "-c", config, "--no-check-update"], env=env) as proc:
            try:
                def started():
                    assert proc.poll() is None
                    try:
                        return b"<html" in api("/login.html").lower()
                    except ConnectionRefusedError:
                        return False
                wait_for(started)
                token = api("/control/login", {"name": "admin", "password": "admin"})

                def control(path="status", body=None):
                    return api("/control/filtering/" + path, body, token)
                wait_for(lambda: api("/control/status", cookie=token)["running"])
                yield control
            finally:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except sp.TimeoutExpired:
                    proc.kill()

    def blocked(ident):
        # /status updates the counts before AGH swaps the DNS engine.
        try:
            return resolve(LOCAL, 53, False, f"ad-{ident}.example.org") == "0.0.0.0"
        except (AssertionError, TimeoutError):
            return False

    def lists():
        return {f["id"]: f for f in control()["filters"]}

    with launch() as control:
        assert set(lists()) == set(FILTER_DOMAINS) and control()["interval"] == 24
        saved, duplicate = control()["whitelist_filters"]
        assert saved["id"] == 4000000000 and duplicate["id"] > saved["id"]
        assert all(f["enabled"] and not f["rules_count"] for f in lists().values())
        time.sleep(5.5)
        assert not hits and not list(cache.glob("*.txt"))
        assert resolve(LOCAL, 53, False, NAME) == ANSWER
        print("PASS no seed, no pre-sync download, DNS already running", flush=True)
        ready.touch()
        wait_for(lambda: hits[33] and lists()[1]["rules_count"])
        first = lists()
        assert hits == Counter({i: 1 for i in FILTER_DOMAINS}), hits
        for i in failing | empty:
            assert not first[i].get("last_updated") and not (cache/f"{i}.txt").exists()
        wait_for(lambda: blocked(1) and blocked(5))
        failing.clear()
        empty.clear()
        wait_for(lambda: all(f["rules_count"] for f in lists().values()))
        assert hits == Counter({21: 2, 48: 2, 33: 2, 1: 1, 5: 1}), hits
        wait_for(lambda: all(blocked(i) for i in FILTER_DOMAINS))
        print("PASS partial HTTP 503 and empty response, retry missing lists only, real DNS blocking", flush=True)

        stamp = (cache/"1.txt").stat().st_mtime_ns
        failing.add(1)
        empty.add(5)
        control("refresh", {"whitelist": False})
        assert (cache/"1.txt").stat().st_mtime_ns == stamp
        wait_for(lambda: blocked(1) and blocked(5))
        failing.clear()
        empty.clear()

        url = first[21]["url"]
        control("set_url", {"url": url, "data": {"url": url, "name": "disabled", "enabled": False}})
        control("remove_url", {"url": first[33]["url"]})
        control("add_url", {"url": base+"/filter_99.txt", "name": "extra"})
        control("add_url", {"url": base+"/filter_88.txt", "name": "allowed", "whitelist": True})
        control("set_rules", {"rules": ["||mine.example.org^"]})
        wait_for(lambda: blocked(99))
        extra = next(f for f in lists().values() if f["name"] == "extra")
        assert extra["id"] > duplicate["id"]
        print("PASS unique IDs across saved subscriptions, blocklists and allowlists", flush=True)
        assert 33 not in lists() and not lists()[21]["enabled"]
        assert "ad-99.example.org" not in (store/"settings.yaml").read_text()
        assert not list(store.rglob("*.txt"))
        print("PASS failed refresh retains data, dashboard settings only in flash", flush=True)

    hits.clear()
    with launch() as control:
        time.sleep(5.5)
        assert not hits and blocked(99) and blocked(1)
        print("PASS service restart uses RAM cache", flush=True)

    # Move just one successful fetch back beyond the default 24-hour TTL.
    expired = cache / "1.txt"
    stale = time.time() - 25 * 3600
    os.utime(expired, (stale, stale))
    failing.add(1)
    with launch() as control:
        wait_for(lambda: hits[1] == 1)
        assert blocked(1) and abs(expired.stat().st_mtime - stale) < 1
        failing.clear()
        wait_for(lambda: expired.stat().st_mtime > stale + 3600)
        assert hits == Counter({1: 2}) and blocked(1)
        print("PASS expired list only, old content kept on failure, retry updates timestamp", flush=True)

    ram.rename(root/"previous-boot")
    hits.clear()
    failing.add(88)
    with launch() as control:
        assert 33 not in lists() and not lists()[21]["enabled"]
        assert resolve(LOCAL, 53, False, "mine.example.org") == "0.0.0.0"
        ready.touch()
        wait_for(lambda: hits[88] and lists()[1]["rules_count"])
        wait_for(lambda: blocked(99) and blocked(1))
        assert hits == Counter({i: 1 for i in (1, 5, 48, 99, 88)}), hits
        failing.clear()
        wait_for(lambda: any(f["rules_count"] for f in control()["whitelist_filters"]))
        assert hits[88] == 2 and hits[1] == 1
        print("PASS cold reboot preserves additions, disabled/deleted lists and user rules, allowlist retry", flush=True)
        control("config", {"enabled": True, "interval": 0})

    # A missing file must be restored even with scheduled refresh disabled.
    ram.rename(root/"second-boot")
    hits.clear()
    with launch() as control:
        assert control()["interval"] == 0
        ready.touch()
        wait_for(lambda: hits[88] and lists()[1]["rules_count"])
        wait_for(lambda: blocked(1) and blocked(99))
        assert hits == Counter({i: 1 for i in (1, 5, 48, 99, 88)}), hits
        print("PASS periodic refresh off still restores enabled subscriptions", flush=True)
        for key in ("filters", "whitelist_filters"):
            for entry in control()[key]:
                control("remove_url", {"url": entry["url"], "whitelist": key == "whitelist_filters"})
        control("config", {"enabled": True, "interval": 24})

    ram.rename(root/"third-boot")
    hits.clear()
    with launch() as control:
        ready.touch()
        time.sleep(5.5)
        assert not hits and not control()["filters"] and not control()["whitelist_filters"]
        assert resolve(LOCAL, 53, True, "mine.example.org") == "0.0.0.0"
        print("PASS deleting all subscriptions survives reboot, custom DNS rules retained", flush=True)
    for server in (source, upstream):
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run this test with assertions enabled")
    if len(sys.argv) == 2:
        sp.run(["unshare", "-Urn", sys.executable, "-B", __file__,
                str(Path(sys.argv[1]).resolve(strict=True)), str(os.stat("/proc/self/ns/net").st_ino)],
               check=True)
    else:
        assert len(sys.argv) == 3 and str(os.stat("/proc/self/ns/net").st_ino) != sys.argv[2]
        sp.run(["ip", "link", "set", "lo", "up"], check=True)
        with tempfile.TemporaryDirectory() as tmp:
            test(sys.argv[1], Path(tmp))
