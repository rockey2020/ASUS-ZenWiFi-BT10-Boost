#!/usr/bin/env python3
"""Loopback HTTPS tests of the fixed GitHub endpoints and SRS download integrity.

Run python3 -B singbox/tests/feeds.py. To replay the upstream data, append the
paths of the two GitHub API responses (DustinWin, Loyalsoldier) followed by
dw-cn.srs, dw-cnip.srs, dw-proxy.srs and ls-cn.srs in that order.
Use JSON_C_FLAGS to override the host json-c package. GEO_CC, GEO_FEED_FLAGS
and GEO_RUNNER allow cross-compilation and emulation.
"""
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
import zlib

GEO = Path(__file__).resolve().parents[1]/"geo"
API = "api.github.com"
RAW = "raw.githubusercontent.com"
TAG = "sing-box-ruleset"
DW = "/DustinWin/ruleset_geodata/"
META = ["/repos"+DW+"releases/tags/"+TAG,
        "/repos/Loyalsoldier/geoip/contents/srs/cn.srs?ref=release"]
NAMES = ["dw-cn.srs", "dw-cnip.srs", "dw-proxy.srs", "ls-cn.srs"]
PATHS = [DW+TAG+"/"+name[3:] for name in NAMES[:3]]+["/Loyalsoldier/geoip/release/srs/cn.srs"]
# Redirect only TCP to the test service. URL, Host and TLS checks stay intact.
WRAPPER = r"""
#include <curl/curl.h>
#include <stdio.h>
#include "feeds.h"
CURLcode __real_curl_easy_perform(CURL *);
CURLcode __wrap_curl_easy_perform(CURL *curl) {
    struct curl_slist *to = curl_slist_append(NULL,"::127.0.0.1:" PORT);
    if (!to || curl_easy_setopt(curl, CURLOPT_CONNECT_TO, to)) return CURLE_FAILED_INIT;
    CURLcode r = __real_curl_easy_perform(curl);
    curl_slist_free_all(to);
    return r;
}
int main(int argc, char **argv) {
    if (argc != 2) return 1;
    printf("%d",feeds_fetch(argv[1]));
    return 0;
}
"""


def metadata(payloads):
    assets = [dict(name=name[3:], size=len(data), digest="sha256:"+hashlib.sha256(data).hexdigest())
              for name, data in zip(NAMES[:3], payloads)]
    data = payloads[-1]
    oid = hashlib.sha1(f"blob {len(data)}\0".encode()+data).hexdigest()
    return [json.dumps(dict(tag_name=TAG, assets=assets)).encode(),
            json.dumps(dict(path="srs/cn.srs", type="file", size=len(data),
                            download_url="https://"+RAW+PATHS[-1], sha=oid)).encode()]


class Origin(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        seen.append((self.headers["Host"], self.path))
        data, status = replies.get(self.path, (b"", 404))
        self.send_response(status)
        if len(data)<2*1024*1024: self.send_header("Content-Length", str(len(data)))
        if status == 302:
            self.send_header("Location", "https://"+RAW+"/other")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass  # the client aborts on oversized content


with tempfile.TemporaryDirectory() as tmp, http.server.HTTPServer(("127.0.0.1", 0), Origin) as server:
    root = Path(tmp)
    stage = root/"stage"
    stage.mkdir(mode=0o700)
    ca, key, source, test = [root/name for name in ("trust", "key", "main.c", "feeds")]
    sp.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","1",
            "-subj","/CN="+API,"-addext",f"subjectAltName=DNS:{API},DNS:{RAW}",
            "-keyout",key,"-out",ca], check=True, stderr=sp.DEVNULL)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(ca, key)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    source.write_text(WRAPPER)
    flags = os.getenv("GEO_FEED_FLAGS")
    if not flags:
        sdk = os.getenv("JSON_C_FLAGS") or sp.check_output(
            ["pkg-config","--cflags","--libs","json-c"],text=True)
        flags = sdk+" "+sp.check_output(
            ["pkg-config","--cflags","--libs","libcurl","openssl","zlib"],text=True)
    sp.run([*shlex.split(os.getenv("GEO_CC", "cc")), "-std=gnu99", "-Os", "-Wall", "-Wextra", "-Werror",
            "-I",GEO,f'-DGEO_CA_FILE="{ca}"',f'-DPORT="{server.server_port}"',source,GEO/"feeds.c",
            "-o",test,"-Wl,--wrap=curl_easy_perform",*shlex.split(flags)],check=True)
    seen, replies = [], {}

    def feed(files, index=None):
        replies.clear()
        for path, data in zip(META+PATHS, (index or metadata(files))+files):
            replies[path] = data, 200

    def run(expected, existing=None):
        seen.clear()
        env = dict(os.environ, https_proxy="https://127.0.0.1:1", no_proxy="", NO_PROXY="")
        result = sp.check_output([*shlex.split(os.getenv("GEO_RUNNER","")),test,stage],
                                 text=True,timeout=35,env=env)
        assert result == str(expected), (result,expected,seen)
        if expected:
            assert sorted(stage.iterdir()) == (existing or []), list(stage.iterdir())
        else:
            assert seen == [(API,p) for p in META]+[(RAW,p) for p in PATHS], seen
            for name, path in zip(NAMES,PATHS):
                file = stage/name
                assert file.read_bytes() == replies[path][0]
                assert stat.S_IMODE(file.stat().st_mode) == 0o600
                file.unlink()

    # Minimal envelopes exercise the download checks. Actual sing-box parsing
    # is tested separately with genuine rule sets.
    fixture = [b"SRS\x02"+zlib.compress(bytes([1,0,selector])+b"srs payload")
               for selector in (2,6,2,6)]
    feed(fixture)
    run(0)
    old = stage/NAMES[2]
    old.write_bytes(b"old")
    run(-1,[old])
    assert old.read_bytes()==b"old"
    old.unlink()
    print("PASS six fixed requests, TLS verification, proxy ignored, private files and no overwrite")

    dw, ls = metadata(fixture)
    duplicate = json.loads(dw)
    duplicate["assets"].append(duplicate["assets"][0])
    for first, second in [(dw.replace(TAG.encode(),b"other"),ls),
                          (json.dumps(duplicate).encode(),ls), (dw+b"garbage",ls),
                          (dw.replace(b"sha256:",b"sha512:"),ls),
                          (dw.replace(b"cnip.srs",b"cnip.json"),ls),
                          (dw,ls.replace(b"srs/cn.srs",b"srs/hk.srs")),
                          (dw,ls.replace(b"https:",b"http:"))]:
        feed(fixture,[first,second])
        run(-2)
        assert len(seen)<=2
    print("PASS invalid metadata, wrong source, duplicate and absent release assets rejected")

    for i in range(4):
        feed(fixture)
        replies[PATHS[i]] = fixture[i][:-1]+b"x", 200
        run(-2)
    for invalid in [b"garbage "*4,fixture[1],fixture[0][:-1],fixture[0]+b"junk",
                    b"SRS\x02"+zlib.compress(b"\1\0\2"+bytes(4*1024*1024))]:
        feed([invalid]+fixture[1:])
        run(-2)
    print("PASS release SHA-256, Git blob ID, SRS selector, zlib integrity and expansion limits")

    for path in META+PATHS:
        for status in (206,302,404):
            feed(fixture)
            replies[path] = b"ignored",status
            run(-1)
            assert seen[-1][1]==path
    for path in (META[0],PATHS[2]):
        feed(fixture)
        replies[path] = bytes(2*1024*1024+1),200
        run(-1)
    print("PASS redirects, HTTP failures and oversized downloads leave no partial files")

    if len(sys.argv)>1:
        assert len(sys.argv)==7
        saved = [Path(f).read_bytes() for f in sys.argv[1:]]
        feed(saved[2:], saved[:2])
        run(0)
        print("PASS replayed both GitHub API responses and all four original SRS downloads")
    ca.write_text("bad CA")
    run(-1)
    assert not seen
    print("PASS invalid CA failed closed")
    server.shutdown()
