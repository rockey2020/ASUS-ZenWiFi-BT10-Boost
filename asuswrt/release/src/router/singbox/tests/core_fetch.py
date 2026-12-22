#!/usr/bin/env python3
"""Exercise the BT10 core downloader with loopback HTTPS and real libcurl.

Optional arguments: a GitHub latest-release JSON file and its ARMv7 tar.gz.
CORE_CC, CORE_LIBS and CORE_RUNNER can select the SDK and ARM emulator.
"""
import hashlib
import http.server
import json
import os
from pathlib import Path
import shlex
import ssl
import subprocess as sp
import sys
import tempfile
import threading

CORE = Path(__file__).resolve().parents[1]/"core"
API = "/repos/SagerNet/sing-box/releases/latest"
ASSETS = "release-assets.githubusercontent.com"
CDN = "https://" + ASSETS + "/blob?signature=example"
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

static int bootstrap, percent;
static void progress(int value) {
    if (value<=percent || value>100) abort();
    percent=value;
}
static curl_socket_t opensocket(void *arg, curlsocktype purpose, struct curl_sockaddr *dest) {
    (void)arg; (void)purpose;
    if (dest->family!=AF_INET) abort();
    struct sockaddr_in *a=(struct sockaddr_in *)&dest->addr;
    fprintf(stderr,"%s:%d\n",inet_ntoa(a->sin_addr),ntohs(a->sin_port));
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
    if (argc==1) {
        int rc=core_latest(&a);
        printf("%d %s %s %lu",rc,a.version,a.digest,a.size);
    } else {
        if (argc!=6) return 1;
        bootstrap=atoi(argv[1]);
        strncpy(a.version,argv[2],sizeof(a.version)-1);
        strncpy(a.digest,argv[3],sizeof(a.digest)-1);
        a.size=strtoul(argv[4],NULL,10);
        int fd=open(argv[5],O_CREAT|O_WRONLY,0600);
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
    def log_message(self, *args):
        pass

    def do_GET(self):
        seen.append((self.headers["Host"], self.path))
        code, body, redirect, length = replies[self.path]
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
    cert, key, trust = root/"cert", root/"key", root/"trust"
    source, exe, dst = root/"test.c", root/"test", root/"archive"
    sp.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "1",
            "-subj", "/CN=github.com", "-addext", "subjectAltName=DNS:github.com,"
            "DNS:api.github.com,DNS:"+ASSETS, "-keyout", key, "-out", cert],
           check=True, stderr=sp.DEVNULL)
    trust.write_bytes(cert.read_bytes())
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(cert, key)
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
        env = dict(os.environ, https_proxy="http://127.0.0.1:1", NO_PROXY="", no_proxy="")
        result = sp.run([*shlex.split(os.getenv("CORE_RUNNER", "")), exe, *args],
                        capture_output=True, env=env, timeout=90, text=True)
        assert result.returncode == 0 and result.stdout == expected, (result, seen)
        return result.stderr.splitlines()

    def meta(doc, success=False):
        body = doc if isinstance(doc, bytes) else json.dumps(doc).encode()
        replies[API] = 200, body, None, True
        run(f"0 {version} {digest} {size}" if success else "-2   0")
        assert seen == [("api.github.com", API)]

    def fetch(rc=0, mode=0, tag=None, sha=None, length=None):
        dst.unlink(missing_ok=True)
        return run(str(rc), str(mode), tag or version, sha or digest,
                   str(size if length is None else length), dst)

    version = "1.14.10"
    blob = bytes(range(256))*250
    size = len(blob)
    digest = hashlib.sha256(blob).hexdigest()
    name = "sing-box-" + version + "-linux-armv7.tar.gz"
    path = "/SagerNet/sing-box/releases/download/v" + version + "/" + name
    item = dict(name=name, digest="sha256:"+digest, size=size, state="uploaded")
    doc = dict(tag_name="v"+version, draft=False, prerelease=False, assets=[item])
    meta(doc, True)
    for wrong in [dict(prerelease=True), dict(draft=True), dict(draft=0), dict(tag_name="v1.14.10-rc.1"),
                  dict(tag_name="v1.14.10\0"), dict(assets=[]), dict(assets=[item, item])]:
        meta(dict(doc, **wrong))
    for wrong in [dict(name=name+"x"), dict(state="open"), dict(size=0), dict(size=32*1024*1024+1),
                  dict(size=str(size)), dict(digest=None), dict(digest="sha256:"+"g"*64)]:
        meta(dict(doc, assets=[dict(item, **wrong)]))
    for wrong in (b"{", b"x"*1048577, json.dumps(doc).encode()+b"{}", json.dumps(doc).encode()+b"\0"):
        meta(wrong)
    print("PASS stable ARMv7 metadata, exact digest and size, no duplicates, truncation or pre-releases")

    replies[path] = 302, b"redirect body", CDN, True
    replies["/blob?signature=example"] = 200, blob, None, True
    for mode in [0, 1]:
        ips = run("0", str(mode), version, digest, str(size), dst)
        assert seen == [("github.com", path), (ASSETS, "/blob?signature=example")]
        assert dst.read_bytes() == blob
        if mode:
            assert ips[0] == "140.82.113.3:443" and ips[1] in {
                f"185.199.{n}.133:443" for n in range(108,112)}, ips
        dst.unlink()
    assert fetch(-1, 2) == [] and not seen  # No name lookup on bootstrap cache miss.
    print("PASS TLS, fixed addresses with DNS blocked, empty resolver cache, exact streamed content")

    for bad in ["1.2.3.4", "1.14", "v1.14.11", "1.14.10-beta", "1234567.1.1", "1.0.00", "../1.2", "1.14.10/x"]:
        fetch(-2, tag=bad)
        assert not seen
    for bad in (0, 32*1024*1024+1):
        fetch(-2, length=bad)
        assert not seen
    for bad in ["https://example.org/", "http://"+ASSETS+"/", "https://"+ASSETS+".test/",
                "https://"+ASSETS+"@example.org/", "https://"+ASSETS+":8443/"]:
        replies[path] = 302, b"", bad, True
        fetch(-1, 1)
        assert seen == [("github.com", path)]
    replies[path] = 302, b"", CDN, True
    replies["/blob?signature=example"] = 302, b"", CDN, True
    fetch(-1, 1)
    assert len(seen) == 2
    print("PASS invalid versions, downgrade to HTTP, unrelated hosts and redirect chains rejected")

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
        version = json.loads(raw)["tag_name"][1:]
        size, digest = len(blob), hashlib.sha256(blob).hexdigest()
        meta(raw, True)
        path = f"/SagerNet/sing-box/releases/download/v{version}/sing-box-{version}-linux-armv7.tar.gz"
        replies[path] = 302, b"", CDN, True
        replies["/blob?signature=example"] = 200, blob, None, True
        fetch(mode=1)
        assert dst.read_bytes() == blob
        print("PASS replayed official release JSON and archive", version, size, digest)
    trust.write_text("invalid cert")
    fetch(-1, 1)
    assert not seen
    print("PASS untrusted TLS blocked")
    server.shutdown()
