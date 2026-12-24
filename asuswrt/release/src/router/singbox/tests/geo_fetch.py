#!/usr/bin/env python3
"""Test the BT10 DB-IP downloader with real libcurl and loopback HTTPS.

Optional arguments: the published dbip.json and its matching .csv.gz archive.
GEO_CC, GEO_CURL_FLAGS and GEO_RUNNER select the SDK and ARM emulator.
"""
import datetime
import gzip
import hashlib
import http.server
import json
import os
from pathlib import Path
import shlex
import ssl
import stat
import subprocess as sp
import sys
import tempfile
import threading

GEO = Path(__file__).resolve().parents[1] / "geo"
HOST = "cdn.jsdelivr.net"
BASE = "/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-rules/"
INDEX = BASE + "dbip.json"
# Observe every attempted URL, including failures before TLS. Redirect TCP only.
WRAPPER = r"""
#include <curl/curl.h>
#include <stdio.h>
#include <stdlib.h>
CURLcode __real_curl_easy_perform(CURL *);
CURLcode __wrap_curl_easy_perform(CURL *curl) {
    char *url = NULL;
    if (curl_easy_getinfo(curl, CURLINFO_EFFECTIVE_URL, &url) || !url) abort();
    fprintf(stderr, "%s\n", url);
    struct curl_slist *map = curl_slist_append(NULL, "::127.0.0.1:" PORT);
    if (!map || curl_easy_setopt(curl, CURLOPT_CONNECT_TO, map)) abort();
    CURLcode r = __real_curl_easy_perform(curl);
    curl_slist_free_all(map);
    return r;
}
"""
MAIN = r"""
#include "fetch.h"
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
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            pass  # hostname mismatch

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.seen.append((self.headers["Host"], self.path))
        body, status, length = self.server.replies.get(self.path, (b"", 404, True))
        if not status:  # connection interrupted before the response
            self.close_connection = True
            return
        self.send_response(status)
        if 300 <= status < 400:
            self.send_header("Location", "/redirect" if status == 307 else "https://github.com/redirect")
        if length:
            self.send_header("Content-Length", str(len(body)))
        else:
            self.send_header("Transfer-Encoding", "chunked")
            body = f"{len(body):x}\r\n".encode() + body + b"\r\n0\r\n\r\n"
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass  # client aborts oversized/error responses


class CDN(http.server.HTTPServer):
    """The same TLS and URL assertions cover DB-IP and the four SRS objects."""
    def __init__(self, root, program, main, flags):
        super().__init__(("127.0.0.1", 0), Origin)
        self.key, self.cert, self.ca = root/"key", root/"cert", root/"trust"
        self.seen, self.names, self.replies = [], [], {}
        self.offline = False
        self.certificate(HOST)
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(self.cert, self.key)
        self.ctx.set_servername_callback(lambda _socket, name, _ctx: self.names.append(name))
        self.socket = self.ctx.wrap_socket(self.socket, server_side=True)
        source, self.test = root/"test.c", root/"test"
        source.write_text(WRAPPER + main)
        if not flags:
            flags = os.getenv("JSON_C_FLAGS") or sp.check_output(
                ["pkg-config", "--cflags", "--libs", "json-c"], text=True)
            flags += " " + sp.check_output(
                ["pkg-config", "--cflags", "--libs", "libcurl", "openssl", "zlib"], text=True)
        sp.run([*shlex.split(os.getenv("GEO_CC", "cc")), "-Wall", "-Wextra", "-Werror",
                "-std=gnu99", "-Os", "-I", GEO, f'-DGEO_CA_FILE="{self.ca}"',
                f'-DPORT="{self.server_port}"', source, GEO/program, "-o", self.test,
                "-Wl,--wrap=curl_easy_perform", *shlex.split(flags)], check=True)
        threading.Thread(target=self.serve_forever, daemon=True).start()

    def certificate(self, host):
        sp.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN="+host, "-addext", "subjectAltName=DNS:"+host,
                "-keyout", self.key, "-out", self.cert], check=True, stderr=sp.DEVNULL)
        self.ca.write_bytes(self.cert.read_bytes())

    def run(self, expected, requests, *args, tls_error=False):
        self.seen.clear()
        self.names.clear()
        # A proxy-enabled host library must ignore these environment settings.
        env = dict(os.environ, https_proxy="http://127.0.0.1:1", no_proxy="", NO_PROXY="")
        result = sp.run([*shlex.split(os.getenv("GEO_RUNNER", "")), self.test, *args],
                        env=env, text=True, capture_output=True, timeout=60)
        assert result.returncode == 0 and result.stdout == str(expected), (result, expected, self.seen)
        assert result.stderr.splitlines() == ["https://"+HOST+p for p in requests], result.stderr
        assert self.names == ([] if self.offline else [HOST]*len(requests)), self.names
        assert self.seen == ([] if tls_error else [(HOST,p) for p in requests]), self.seen

    def failures(self, paths, run):
        page = self.replies[paths[0]]
        for length in (True, False):
            self.replies[paths[0]] = page[0].ljust(4097), 200, length
            run(-2, paths[:1])
        self.replies[paths[0]] = page
        for i, path in enumerate(paths):
            original = self.replies[path]
            self.replies[path] = b"", 200, True
            run(-1, paths[:i+1])
            for status in (0, 206, 301, 302, 303, 307, 308, 404, 503):
                self.replies[path] = original[0], status, True
                run(-1, paths[:i+1])
            self.replies[path] = original
        print("PASS interrupted connections, partial responses, redirects and HTTP failures")

    def bad_tls(self, index, run):
        self.certificate("wrong.example.org")
        run(-1, [index], tls_error=True)  # untrusted issuer
        self.ctx.load_cert_chain(self.cert, self.key)
        run(-1, [index], tls_error=True)  # trusted issuer, wrong hostname
        self.shutdown()
        self.server_close()
        self.offline = True
        run(-1, [index], tls_error=True)  # no listening socket
        print("PASS untrusted issuer, certificate hostname mismatch and offline, no fallback")


def check(root, cdn):
    out = root/"archive"
    month = json.loads((GEO/"snapshot.json").read_text())["month"]
    first = datetime.date.fromisoformat(month + "-01")
    previous = (first - datetime.timedelta(days=1)).strftime("%Y-%m")
    following = (first + datetime.timedelta(days=32)).strftime("%Y-%m")
    blob = gzip.compress(b"CSV\n", mtime=0)
    digest = hashlib.sha1(gzip.decompress(blob)).hexdigest()
    doc = dict(month=month, size=len(blob), sha256=hashlib.sha256(blob).hexdigest(), csv_sha1=digest)
    path = BASE + "dbip/" + doc["sha256"] + ".csv.gz"
    page = json.dumps(doc).encode()
    cdn.replies[INDEX] = page, 200, True
    cdn.replies[path] = blob, 200, True

    def run(expected, requests, version=month, tls_error=False):
        cdn.run(expected, requests, version, out, tls_error=tls_error)
        if isinstance(expected, int):
            assert not out.exists()

    run(digest, [INDEX, path])
    assert out.read_bytes() == blob and stat.S_IMODE(out.stat().st_mode) == 0o600
    cdn.run(-1, [INDEX], month, out)
    assert out.read_bytes() == blob
    out.unlink()
    print("PASS jsDelivr only, verified TLS, proxy ignored, private archive and no overwrite")

    for bad in (month[:5]+"00", month[:5]+"13", month[:5]+"1", month+"?", "xxxx-xx", month[:5]+".."):
        run(-2, [], bad)
    for field in doc:
        cdn.replies[INDEX] = json.dumps({k:v for k,v in doc.items() if k!=field}).encode(), 200, True
        run(-2, [INDEX])
    for wrong in [dict(month=previous), dict(month=following), dict(month=month+"\0"),
                  dict(size=True), dict(size="24"), dict(size=0), dict(size=1.5),
                  dict(size=12*1024*1024+1), dict(size=2**32+len(blob)), dict(url="https://example.org"),
                  dict(sha256="g"*64), dict(sha256="C"*64), dict(sha256=doc["sha256"]+"\0"),
                  dict(sha256="f"*63), dict(csv_sha1=None), dict(csv_sha1="a"*41),
                  dict(csv_sha1="A"*40), dict(csv_sha1="z"*40), dict(csv_sha1=digest+"\0")]:
        cdn.replies[INDEX] = json.dumps(dict(doc, **wrong)).encode(), 200, True
        run(-2, [INDEX])
    for bad in (b"{", b"[]", page+b"{}", page+b"\0", b'{"size":1,'+page[1:]):
        cdn.replies[INDEX] = bad, 200, True
        run(-2, [INDEX])
    print("PASS invalid versions, stale/future months, schema, sizes and malformed digests rejected")

    cdn.replies[INDEX] = page, 200, True
    cdn.failures([INDEX, path], run)
    cdn.replies[INDEX] = page.ljust(4096), 200, False
    run(digest, [INDEX, path])
    out.unlink()
    cdn.replies[INDEX] = page, 200, True
    for body in (blob[:-1], blob[:-1]+b"X", blob+b"X"):
        for length in (True, False):
            cdn.replies[path] = body, 200, length
            run(-2, [INDEX, path])
    cdn.replies[path] = blob, 200, True
    print("PASS short, long and tampered gzip responses rejected with and without Content-Length")

    if len(sys.argv)>1:
        assert len(sys.argv)==3
        raw, blob = (Path(arg).read_bytes() for arg in sys.argv[1:])
        actual = json.loads(raw)
        path = BASE + "dbip/" + hashlib.sha256(blob).hexdigest() + ".csv.gz"
        cdn.replies[INDEX] = raw, 200, True
        cdn.replies[path] = blob, 200, True
        run(hashlib.sha1(gzip.decompress(blob)).hexdigest(), [INDEX, path], actual["month"])
        assert out.read_bytes() == blob
        out.unlink()
        print("PASS replayed jsDelivr DB-IP manifest, full archive and CSV digest", actual["month"])
    cdn.bad_tls(INDEX, run)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        with CDN(Path(temp), "fetch.c", MAIN, os.getenv("GEO_CURL_FLAGS")) as server:
            check(Path(temp), server)
