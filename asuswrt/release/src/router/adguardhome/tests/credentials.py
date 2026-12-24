#!/usr/bin/env python3
"""Test the ASUS AdGuard Home account CGI off-device.

Host dependencies: cc, libjson-c-dev, libssl-dev, libcrypt.so.1 with bcrypt.
Override CC, CFLAGS, LDLIBS and RUNNER for a cross compiler and QEMU.
"""
import ctypes
import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

ROUTER = Path(__file__).resolve().parents[2]
HTTPD = ROUTER / "httpd"
NETTLE = ROUTER / "nettle"

HARNESS = r'''
#include <assert.h>
#include <stdlib.h>
#include "agh_auth.h"
#include "../adguardhome/credentials.h"

static int notified;
int auth_result;
static int is_routing_enabled(void) { return !getenv("AP_MODE"); }
static int nvram_match(const char *name, const char *value) {
    assert(!strcmp(name, "re_mode") && !strcmp(value, "1"));
    return !!getenv("REPEATER");
}
static int notify_rc(const char *service) {
    assert(!strcmp(service, "restart_adguardhome"));
    ++notified;
    return !!getenv("NOTIFY_FAILED");
}

/* HANDLERS */

int main(int argc, char **argv) {
    if (argc == 1) {
        char u[33], h[61];
        if (agh_credentials_read(u, h)) return 1;
        printf("%s\n%s\n", u, h);
        return 0;
    }
    const char *ref = "https://router.asus.com:8443/Advanced_WAN_Content.asp";
    const char *host = "router.asus.com:8443";
    assert(agh_request_allowed("GET", 0, 0, 1, 0, ref, host, 1));
    assert(agh_request_allowed("POST", 55, 0, 1, 1, ref, host, 1));
    assert(!agh_request_allowed("POST", 0, 0, 1, 1, ref, host, 1));
    assert(!agh_request_allowed("GET", 55, 0, 1, 1, ref, host, 1));
    assert(!agh_request_allowed("POST", 55, 1, 1, 1, ref, host, 1));
    assert(!agh_request_allowed("POST", 55, 0, 0, 1, ref, host, 1));
    assert(!agh_request_allowed("POST", 55, 0, 1, 0, ref, host, 1));
    assert(!agh_request_allowed("POST", 55, 0, 1, 1, ref, host, 0));
    assert(!agh_request_allowed("POST", 55, 0, 1, 1, NULL, host, 1));
    assert(!agh_request_allowed("POST", 55, 0, 1, 1, ref, "router.asus.com", 1));
    assert(!agh_request_allowed("POST", 55, 0, 1, 1, "https://router.asus.com:17300/", host, 1));
    assert(!agh_request_allowed("HEAD", 0, 0, 1, 0, ref, host, 1));
    assert(!agh_request_allowed("POST", 1025, 0, 1, 1, ref, host, 1));
    auth_result = !!getenv("NO_LOGIN");
    agh_input("adguardhome.cgi", stdin, atoi(argv[1]), NULL);
    printf("%d ", notified);
    agh_output("adguardhome.cgi", stdout);
    return 0;
}
'''


def main(work):
    endpoint = (HTTPD / "web.c").read_text()
    handlers = endpoint[endpoint.index("static char agh_reply"):endpoint.index("static char *sb_reply")]
    handlers = handlers[:handlers.index("#if")]
    assert 'agh_input, agh_output, do_auth' in endpoint
    source = work / "harness.c"
    source.write_text(HARNESS.replace("/* HANDLERS */", handlers))
    private = work / "store"
    creds = private / "credentials"
    exe = work / "cgi"
    libs = ["blowfish", "blowfish-bcrypt", "base64-encode", "base64-decode"]
    subprocess.run([
        *shlex.split(os.getenv("CC", "cc")), "-Wall", "-std=gnu11", "-Os", "-Werror",
        f'-DAGH_CREDENTIAL_DIR="{private}"', "-I", HTTPD,
        *shlex.split(os.getenv("CFLAGS", "-I/usr/include/json-c")),
        source, HTTPD / "agh_auth.c", *(NETTLE / f"{src}.c" for src in libs),
        *shlex.split(os.getenv("LDLIBS", "-ljson-c -lcrypto")), "-o", exe,
    ], check=True)
    cli = [*shlex.split(os.getenv("RUNNER", "")), exe]

    def request(content=b"", ok=True, notify=None, **env):
        if isinstance(content, dict):
            content = json.dumps(content).encode()
        result = subprocess.check_output(
            [*cli, str(len(content))], input=content, env=dict(os.environ, **env)
        )
        count, message = result.split(b" ", 1)
        data = json.loads(message)
        assert int(count) == (int(bool(content) and ok) if notify is None else notify), result
        assert data["ok"] is ok, result
        assert set(data) == ({"ok", "username", "default_password"} if ok else {"ok", "error"})
        return data

    crypt = ctypes.CDLL("libcrypt.so.1").crypt
    crypt.restype = ctypes.c_char_p

    def check(user, password):
        record = subprocess.check_output(cli)
        name, digest = record.splitlines()
        assert name.decode() == user and digest.startswith(b"$2b$10$") and len(digest) == 60
        assert crypt(password.encode(), digest) == digest
        if creds.exists():
            assert creds.read_bytes() == record
            assert private.stat().st_mode & 0o777 == 0o700
            assert creds.stat().st_mode & 0o777 == 0o600
        return digest

    assert request() == dict(ok=True, username="admin", default_password=True)
    check("admin", "admin")
    assert not private.exists()
    for mode in ("NO_LOGIN", "REPEATER", "AP_MODE"):
        request(dict(username="new", password="password"), ok=False, **{mode: "1"})
    assert not private.exists()
    for user, pwd in (("dns.admin-01", "测试密码 +&%=! "), ("z"*32, "x"*72),
                      ("spaced", " \u3000 密码 test \u3000 "), ("new-user", "admin"), ("admin", "abc\\u0000é\"!")):
        post = dict(username=user, password=pwd)
        expected = dict(ok=True, username=user, default_password=pwd == "admin")
        assert request(post) == request() == expected
        old = check(user, pwd)
        assert request(post) == expected
        assert old != check(user, pwd)
    saved = creds.read_bytes()
    for bad in ("", "admin\n", "a"*33, "\u0000", "name:foo", "a'!", "汉字"):
        request(dict(username=bad, password="x"), ok=False)
    # ECMAScript String.trim() in AGH's login UI rejects blank passwords.
    spaces = [0x20, 0xa0, 0x1680, *range(0x2000, 0x200b), 0x2028, 0x2029,
              0x202f, 0x205f, 0x3000, 0xfeff]
    for bad in [" ", "   ", "\u3000", " \u3000\u00a0\ufeff ", *map(chr, spaces)]:
        request(dict(username="x", password=bad), ok=False)
    for bad in ("", "x"*73, "字"*25, "x\u0000y", "\r\n", "\u007f", "\u0080", True, [], 3, None):
        request(dict(username="x", password=bad), ok=False)
    for bad in (b" "*1025, b"{}", b"[]", b'{"username":"x","password":"x","password":"y"}',
                b'{"username":"x","password":"x"}\x00', b'{"username":"x","password":"x"}{}',
                b'{"username":"x","password":"\\ud800"}', b'{"username\\u0000":"x","password":"x"}',
                b'{"username":"x","password":"\xff"}', b'{"username":"x","password":"x","extra":true}'):
        request(bad, ok=False)
    assert creds.read_bytes() == saved
    creds.chmod(0o644)
    assert request(ok=False)["error"] == "Cannot read credentials from JFFS"
    creds.chmod(0o600)
    creds.write_bytes(saved[:-1])
    assert request(ok=False)["error"] == "Cannot read credentials from JFFS"
    result = request(dict(username="user.1", password="pink"), ok=False, notify=1, NOTIFY_FAILED="1")
    assert result["error"] == "Saved, service notification failed"
    assert request() == dict(ok=True, username="user.1", default_password=False)
    check("user.1", "pink")
    creds.rename(work / "unsafe-target")
    creds.symlink_to(work / "unsafe-target")
    request(ok=False)
    private.rename(work / "unsafe-directory")
    private.symlink_to(work / "unsafe-directory", target_is_directory=True)
    request(ok=False)
    request(dict(username="x", password="x"), ok=False)
    print("PASS ASUS admin gate, UTF-8, bcrypt, atomic file, validation, restart notification")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))
