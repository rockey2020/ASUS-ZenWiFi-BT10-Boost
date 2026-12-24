#!/usr/bin/env python3
"""Exercise the BT10 core downloader with loopback HTTPS and real libcurl.

Optional arguments: the jsDelivr latest.json manifest and its matching ARMv7 XZ file.
CORE_CC, CORE_LIBS and CORE_RUNNER can select the SDK and ARM emulator.
"""
import hashlib
import http.server
import json
import lzma
import os
from pathlib import Path
import shlex
import ssl
import subprocess as sp
import sys
import tempfile
import threading

CORE = Path(__file__).resolve().parents[1]/"core"
HOST = "cdn.jsdelivr.net"
BASE = "/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/"
API = BASE + "latest.json"
ADDRESSES = {"104.16.179.112:443", "104.16.180.112:443"}
# The bootstrap test records libcurl's chosen numeric address before routing
# the socket to our TLS server. The normal test only maps the transport.
WRAPPER = r"""
#include <arpa/inet.h>
#include <curl/curl.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include "fetch.h"

static int bootstrap, percent, sockets;
static void progress(int value) {
    if (value<=percent || value>100) abort();
    percent=value;
}
static curl_socket_t opensocket(void *arg, curlsocktype purpose, struct curl_sockaddr *dest) {
    (void)arg; (void)purpose;
    if (dest->family!=AF_INET) abort();
    struct sockaddr_in *a=(struct sockaddr_in *)&dest->addr;
    fprintf(stderr,"%s:%d\n",inet_ntoa(a->sin_addr),ntohs(a->sin_port));
    if (bootstrap==3 && !sockets++) return CURL_SOCKET_BAD;
    a->sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    a->sin_port=htons(atoi(PORT));
    return socket(dest->family,dest->socktype,dest->protocol);
}
CURLcode __real_curl_easy_perform(CURL *c);
CURLcode __wrap_curl_easy_perform(CURL *c) {
    struct curl_slist *map=NULL;
    if (bootstrap) {
        if (curl_easy_setopt(c,CURLOPT_OPENSOCKETFUNCTION,opensocket)) abort();
        if (bootstrap==2 && curl_easy_setopt(c,CURLOPT_RESOLVE,NULL)) abort();
    } else {
        map=curl_slist_append(NULL,"::127.0.0.1:" PORT);
        if (!map || curl_easy_setopt(c,CURLOPT_CONNECT_TO,map)) abort();
    }
    CURLcode r=__real_curl_easy_perform(c);
    curl_slist_free_all(map);
    return r;
}
int main(int argc, char **argv) {
    struct core_asset a={0};
    if (argc<=2) {
        if (argc==2) bootstrap=atoi(argv[1]);
        int rc=core_latest(&a,bootstrap);
        printf("%d %s %s %lu %s",rc,a.version,a.digest,a.size,a.program);
    } else {
        if (argc!=7) return 1;
        bootstrap=atoi(argv[1]);
        strncpy(a.version,argv[2],sizeof(a.version)-1);
        strncpy(a.digest,argv[3],sizeof(a.digest)-1);
        a.size=strtoul(argv[4],NULL,10);
        strncpy(a.program,argv[5],sizeof(a.program)-1);
        int fd=open(argv[6],O_CREAT|O_WRONLY,0600);
        if (fd<0) return 2;
        int rc=bootstrap ? core_bootstrap(&a,fd,progress) : core_fetch(&a,fd,progress);
        if (close(fd) || (rc==0)!=(percent==100)) abort();
        printf("%d",rc);
    }
    return 0;
}
"""


class Origin(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def handle(self):
        try:
            super().handle()
        except (BrokenPipeError, ConnectionResetError):
            # A hostname mismatch closes TLS before an HTTP request.
            pass

    def log_message(self, *args):
        pass

    def do_GET(self):
        seen.append((self.headers["Host"], self.path))
        code, body, redirect, length = replies.get(self.path, (404, b"", None, True))
        self.send_response(code)
        if redirect:
            self.send_header("Location", redirect)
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
            pass


with tempfile.TemporaryDirectory() as tmp, http.server.HTTPServer(("127.0.0.1", 0), Origin) as server:
    root = Path(tmp)
    cert, tls_key, trust = root/"cert", root/"key", root/"trust"
    source, exe, dst = root/"test.c", root/"test", root/"archive"

    def certificate(host):
        sp.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "1",
                "-subj", "/CN="+host, "-addext", "subjectAltName=DNS:"+host,
                "-keyout", tls_key, "-out", cert],
               check=True, stderr=sp.DEVNULL)

    certificate(HOST)
    trust.write_bytes(cert.read_bytes())
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, tls_key)
    names = []
    ctx.set_servername_callback(lambda _socket, name, _context: names.append(name))
    server.socket = ctx.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    source.write_text(WRAPPER)
    flags = os.environ.get("CORE_LIBS")
    if not flags:
        flags = os.getenv("JSON_C_FLAGS") or sp.check_output(
            ["pkg-config", "--cflags", "--libs", "json-c"], text=True)
        flags += " " + sp.check_output(["pkg-config", "--cflags", "--libs", "libcurl", "openssl"], text=True)
    sp.run([*shlex.split(os.getenv("CORE_CC", "cc")), "-std=gnu99", "-Wall", "-Wextra", "-Werror",
            "-Os", "-I", CORE, f'-DCORE_CA_FILE="{trust}"', f'-DPORT="{server.server_port}"',
            source, CORE/"fetch.c", "-Wl,--wrap=curl_easy_perform", "-o", exe,
            *shlex.split(flags)], check=True)
    replies, seen = {}, []

    def run(expected, *args):
        seen.clear()
        names.clear()
        env = dict(os.environ, https_proxy="http://127.0.0.1:1", NO_PROXY="", no_proxy="")
        result = sp.run([*shlex.split(os.getenv("CORE_RUNNER", "")), exe, *args],
                        capture_output=True, env=env, timeout=90, text=True)
        assert result.returncode == 0 and result.stdout == expected, (result, seen)
        # No other host or redirect is permitted, even when TLS fails.
        assert len(names) <= 1 and all(name == HOST for name in names), names
        assert all(host == HOST for host, path in seen), seen
        return result.stderr.splitlines()

    def meta(doc, success=False):
        body = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        replies[API] = 200, body, None, True
        run(f"0 {version} {digest} {size} {program}" if success else "-2   0 ")
        assert seen == [(HOST, API)]

    def fetch(rc=0, mode=0, tag=None, sha=None, length=None):
        dst.unlink(missing_ok=True)
        return run(str(rc), str(mode), tag or version, sha or digest,
                   str(size if length is None else length), program, dst)

    def download():
        replies[path] = 200, blob, None, True
        for mode in [0, 1, 3]:
            ips = fetch(mode=mode)
            assert seen == [(HOST, path)] and names == [HOST]
            assert dst.read_bytes() == blob
            if mode == 1:
                assert len(ips) == 1 and ips[0] in ADDRESSES, ips
            if mode == 3:
                assert len(ips) == 2 and set(ips) == ADDRESSES, ips

    version = "1.14.10"
    payload = os.urandom(64000)
    blob = lzma.compress(payload, check=lzma.CHECK_CRC32)
    size = len(blob)
    digest = hashlib.sha256(blob).hexdigest()
    program = hashlib.sha256(payload).hexdigest()
    path = BASE + f"sing-box-{version}-linux-armv7.xz"
    doc = dict(version=version, size=size, sha256=digest, program_sha256=program,
               arch="linux-armv7", format="xz")
    meta(doc, True)
    ips = run(f"0 {version} {digest} {size} {program}", "1")
    assert len(ips) == 1 and ips[0] in ADDRESSES and seen == [(HOST, API)]
    assert run("-1   0 ", "2") == [] and not seen and not names
    print("PASS DNS-free manifest fetch and blocked resolver fallback during bootstrap")
    meta(json.dumps(doc).encode().ljust(2048), True)
    for field in doc:
        meta({k: v for k, v in doc.items() if k != field})
    for wrong in [dict(version="1.14.10-rc.1"), dict(version="1.14.10\0"), dict(version="v1.14.10"),
                  dict(arch="linux-arm64"), dict(format="tar.gz"), dict(size=0), dict(size=-1),
                  dict(size=20*1024*1024+1), dict(size=str(size)), dict(size=True), dict(url="https://example.org"),
                  dict(sha256=None), dict(sha256="g"*64), dict(sha256=digest+"\0"),
                  dict(program_sha256=program[:-1]), dict(program_sha256="X"*64)]:
        meta(dict(doc, **wrong))
    for wrong in (b"{", b"x"*2049, json.dumps(doc).encode()+b"{}", json.dumps(doc).encode()+b"\0"):
        meta(wrong)
    print("PASS jsDelivr stable ARMv7 XZ metadata, both SHA-256 fields, size and schema validation")

    download()
    assert fetch(-1, 2) == [] and not seen and not names  # No lookup on bootstrap cache miss.
    print("PASS only cdn.jsdelivr.net, normal and DNS-free TLS, both bootstrap IPs, resolver miss blocked")

    for bad in ["1.2.3.4", "1.14", "v1.14.11", "1.14.10-beta", "1234567.1.1", "1.0.00", "../1.2", "1.14.10/x"]:
        fetch(-2, tag=bad)
        assert not seen
    for bad in (0, 20*1024*1024+1):
        fetch(-2, length=bad)
        assert not seen
    for code, location in [(301, "/other"), (302, "https://github.com/"), (303, "http://"+HOST+"/"),
                           (307, "https://"+HOST+"/other"), (308, "https://example.org/")]:
        replies[path] = replies[API] = code, b"redirect", location, True
        for mode in (0, 1):
            fetch(-1, mode)
            assert seen == [(HOST, path)] and not dst.stat().st_size
        run("-1   0 ")
        assert seen == [(HOST, API)]
    print("PASS invalid versions and redirects blocked for both metadata and executable")

    replies[path] = 200, blob, None, False
    fetch(-2, sha="0"*64)
    fetch(-2, length=size+1)
    fetch(-2, length=size-1)
    replies[path] = 200, blob, None, True
    fetch(-2, length=size-1)
    replies[path] = 206, blob, None, True
    fetch(-1)
    print("PASS SHA-256 mismatch, partial response, short and oversized streams rejected")

    if len(sys.argv) == 3:
        raw, blob = (Path(arg).read_bytes() for arg in sys.argv[1:])
        version = json.loads(raw)["version"]
        size, digest = len(blob), hashlib.sha256(blob).hexdigest()
        program = hashlib.sha256(lzma.decompress(blob)).hexdigest()
        meta(raw, True)
        path = BASE + f"sing-box-{version}-linux-armv7.xz"
        download()
        print("PASS replayed jsDelivr manifest and XZ", version, size, digest, program)
    replies[path] = 200, blob, None, True
    certificate("wrong.example.org")
    trust.write_bytes(cert.read_bytes())
    # First use a different trust anchor. Then trust the server's new
    # certificate but require it to identify the correct CDN hostname.
    for replace_server_cert in (False, True):
        if replace_server_cert:
            ctx.load_cert_chain(cert, tls_key)
        for mode in (0, 1):
            fetch(-1, mode)
            assert not seen and not dst.stat().st_size
    print("PASS untrusted issuer and certificate hostname mismatch blocked")
    server.shutdown()
