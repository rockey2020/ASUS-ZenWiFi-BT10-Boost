#!/usr/bin/env python3
"""Loopback TLS validation of the BT10 DB-IP client with real libcurl.

Run with Python 3, openssl, pkg-config and libcurl development headers.
Optional arguments are a saved DB-IP index and the matching monthly CSV.gz.
GEO_CC, GEO_CURL_FLAGS and GEO_RUNNER can select the ARM toolchain / emulator.
"""
import gzip
import hashlib
import http.server
import os
from pathlib import Path
import re
import shlex
import ssl
import stat
import subprocess as sp
import sys
import tempfile
import threading

HERE = Path(__file__).resolve().parent.parent / "geo"
INDEX = "/db/download/ip-to-country-lite"
BASE = "/free/dbip-country-lite-"
# Redirect TCP only. Hostname, certificate checks and HTTP request remain real.
WRAPPER = r"""
#include <curl/curl.h>
#include <stdio.h>
#include "fetch.h"
CURLcode __real_curl_easy_perform(CURL *);
CURLcode __wrap_curl_easy_perform(CURL *curl) {
    struct curl_slist *map = curl_slist_append(NULL, "::127.0.0.1:" PORT);
    if (!map || curl_easy_setopt(curl, CURLOPT_CONNECT_TO, map)) return CURLE_FAILED_INIT;
    CURLcode r = __real_curl_easy_perform(curl);
    curl_slist_free_all(map);
    return r;
}
int main(int argc, char **argv) {
    if (argc != 3) return 1;
    unsigned char digest[20];
    int code = geo_fetch(argv[1], argv[2], digest);
    if (code) printf("%d", code);
    else for (int i=0;i<20;i++) printf("%02x",digest[i]);
    return 0;
}
"""


class Origin(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        seen.append((self.headers["Host"], self.path))
        body, status, length = replies[self.path]
        self.send_response(status)
        if status == 302:
            self.send_header("Location", "https://db-ip.com" + INDEX)
        if length:
            self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass  # client aborts oversize/error responses


with tempfile.TemporaryDirectory() as temp, http.server.HTTPServer(("127.0.0.1", 0), Origin) as srv:
    root = Path(temp)
    key, cert = root/"key", root/"cert"
    ca, out, test = root/"trust", root/"archive", root/"fetch"
    sp.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
            "-subj", "/CN=db-ip.com", "-addext", "subjectAltName=DNS:db-ip.com,DNS:download.db-ip.com",
            "-keyout", key, "-out", cert], check=True, stderr=sp.DEVNULL)
    ca.write_bytes(cert.read_bytes())
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    source = root/"test.c"
    source.write_text(WRAPPER)
    flags = os.environ.get("GEO_CURL_FLAGS") or sp.check_output(
        ["pkg-config", "--cflags", "--libs", "libcurl"], text=True)
    sp.run([*shlex.split(os.getenv("GEO_CC", "cc")), "-Wall", "-Wextra", "-Werror",
            "-std=gnu99", "-Os", "-I", HERE, f'-DGEO_CA_FILE="{ca}"',
            f'-DPORT="{srv.server_port}"', source, HERE/"fetch.c", "-o", test,
            "-Wl,--wrap=curl_easy_perform", *shlex.split(flags)], check=True)
    seen, replies = [], {}

    def run(expected, version="2026-12"):
        seen.clear()
        # A proxy-enabled host library must ignore these environment settings.
        env = dict(os.environ, https_proxy="http://127.0.0.1:1", no_proxy="", NO_PROXY="")
        got = sp.check_output([*shlex.split(os.getenv("GEO_RUNNER", "")), test, version, out],
                              env=env, text=True, timeout=30)
        assert got == str(expected), (got, expected, version, seen)

    path = BASE + "2026-12.csv.gz"
    blob = gzip.compress(b"CSV\n")
    digest = hashlib.sha1(gzip.decompress(blob)).hexdigest()
    page = (f'<dl><dd>CSV</dd><dt>SHA1SUM</dt><dd class="small">{digest}</dd></dl>'
            f'<a href="https://download.db-ip.com{path}"></a>'
            f'<dl><dd>MMDB</dd><dt>SHA1SUM</dt><dd>{"f"*40}</dd></dl>').encode()
    replies[INDEX] = page, 200, True
    replies[path] = blob, 200, True
    run(digest)
    assert seen == [("db-ip.com", INDEX), ("download.db-ip.com", path)]
    assert out.read_bytes() == blob and stat.S_IMODE(out.stat().st_mode) == 0o600
    run(-1)
    assert out.read_bytes() == blob
    out.unlink()
    print("PASS verified TLS, fixed hosts, environment proxy ignored, private archive and no overwrite")

    for bad in ("2026-00", "2026-13", "2026-1", "2026-12?", "xxxx-xx", "2026-.."):
        run(-2, bad)
        assert not seen
    for bad in [page.replace(b"2026-12", b"2026-11"), page.replace(b"https:", b"http:"),
                page.replace(b".csv.gz", b".csv.gz?more"), page.replace(b"download.", b"other."),
                page.replace(digest.encode(), b"g"*40), page.replace(digest.encode(), b"f"*41),
                page.replace(b"CSV", b"MMDB"), page.replace(b"SHA1SUM", b"SHA256SUM", 1)]:
        replies[INDEX] = bad, 200, True
        run(-2)
        assert len(seen) == 1 and not out.exists()
    print("PASS bad version, stale month, URL mismatch, non-CSV and bad digest rejected")

    for which, payload in [(INDEX, page), (path, blob)]:
        for status in (206, 302, 404):
            replies[which] = payload, status, True
            run(-1)
            assert len(seen) == (1 if which == INDEX else 2) and not out.exists()
        replies[which] = bytes((128*1024 if which == INDEX else 12*1024*1024)+1), 200, False
        run(-1)
        assert not out.exists()
        replies[which] = payload, 200, True
    print("PASS redirects, partial responses, HTTP errors, oversize streams, interrupted file cleanup")

    if len(sys.argv) == 3:
        index, archive = map(Path, sys.argv[1:])
        match = re.fullmatch(r"dbip-country-lite-(\d{4}-\d{2})\.csv\.gz", archive.name)
        version = match.group(1)
        replies[INDEX] = index.read_bytes(), 200, True
        replies[BASE + version + ".csv.gz"] = archive.read_bytes(), 200, True
        run(hashlib.sha1(gzip.decompress(archive.read_bytes())).hexdigest(), version)
        assert out.read_bytes() == archive.read_bytes()
        out.unlink()
        print("PASS replayed DB-IP page, full archive and uncompressed digest", version)

    ca.write_text("invalid trust store")
    run(-1)
    assert not seen and not out.exists()
    srv.shutdown()
    print("PASS TLS failed closed with an invalid CA file")
