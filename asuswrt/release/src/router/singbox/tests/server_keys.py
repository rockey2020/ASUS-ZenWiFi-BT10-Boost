#!/usr/bin/env python3
"""Verify router-generated credentials and pins with OpenSSL and sing-box.
Usage: server_keys.py SING_BOX [ARM_CREDENTIAL_HELPER_WRAPPER]
"""
import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shlex
import subprocess as sp
import sys
import tempfile
import uuid

HERE = Path(__file__).resolve().parent
EXE = Path(sys.argv[1]).resolve(strict=True)


def openssl(data, *args):
    return sp.check_output(["openssl", *args], input=data)


def verify_tls(item):
    cert = item["certificate"].encode()
    key = item["key"].encode()
    der = openssl(cert, "x509", "-outform", "DER")
    assert sha256(der).digest().hex(":").upper() == item["fingerprint"]
    pub = openssl(cert, "x509", "-noout", "-pubkey")
    spki = openssl(pub, "pkey", "-pubin", "-outform", "DER")
    assert spki == openssl(key, "pkey", "-pubout", "-outform", "DER")
    assert sha256(spki).digest() == base64.b64decode(item["pin"], validate=True)
    assert b"prime256v1" in openssl(pub, "pkey", "-pubin", "-text", "-noout")
    san = openssl(cert, "x509", "-noout", "-ext", "subjectAltName")
    assert b"Subject Alternative Name" in san
    match = "-checkhost" if b"DNS:" in san else "-checkip"
    assert b"does match certificate" in openssl(cert, "x509", "-noout", match, item["host"])
    assert b"2045" in openssl(cert, "x509", "-noout", "-enddate")


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    if len(sys.argv) > 2:
        cli = Path(sys.argv[2]).resolve(strict=True)
    else:
        cli = root/"keys"
        flags = os.getenv("JSON_C_FLAGS") or sp.check_output(["pkg-config", "--cflags", "--libs", "json-c"], text=True)
        sp.run(["cc", "-Wall", "-Wextra", "-Werror", "-std=gnu99", HERE/"server_keys.c",
                "-o", cli, *shlex.split(flags), "-lssl", "-lcrypto"], check=True)

    def run(item, mode="check", valid=True):
        res = sp.run([cli, mode], input=json.dumps(item), stdout=sp.PIPE, text=True, timeout=15)
        assert res.returncode == (0 if valid else 1), (item["type"], mode, res.returncode)
        if valid and mode == "generate":
            return json.loads(res.stdout)

    def fresh(kind, host):
        item = run(dict(type=kind, host=host), "generate")
        run(item)
        if kind != "hysteria2":
            assert uuid.UUID(item["uuid"]).version == 4
        if kind != "ws":
            value = item["private_key" if kind == "reality" else "password"]
            assert re.fullmatch("[A-Za-z0-9_-]{43}", value)
            assert len(base64.urlsafe_b64decode(value + "=")) == 32
        if kind != "reality":
            verify_tls(item)
        return item

    reality = fresh("reality", "home.test")
    ws = fresh("ws", "home.test")
    hy = fresh("hysteria2", "192.0.2.1")
    other = fresh("ws", "2001:db8::1")
    assert len({x["uuid"] for x in (reality, ws, other)}) == 3
    assert len({x["pin"] for x in (hy, ws, other)}) == 3
    assert re.fullmatch("[0-9a-f]{16}", reality["short_id"])
    print("PASS unique credentials, P-256, IPv4/IPv6/DNS SAN, SPKI and certificate pins")

    for field, value in [("key", "/etc/key.pem"), ("certificate", "/etc/certificate.pem"),
                         ("key", other["key"]), ("certificate", ws["certificate"]*2),
                         ("key", ws["key"]+"\0path"), ("pin", other["pin"]),
                         ("fingerprint", other["fingerprint"]), ("host", "other.test"),
                         ("uuid", "00000000-0000-0000-0000-000000000000")]:
        run({**ws, field: value}, valid=False)
    # Corrupt a scalar byte while preserving the public point inside PKCS#8.
    secret = bytearray(openssl(ws["key"].encode(), "pkey", "-outform", "DER"))
    secret[secret.index(b"\x04\x20")+2] ^= 1
    damaged = openssl(secret, "pkcs8", "-inform", "DER", "-topk8", "-nocrypt")
    run(dict(ws, key=damaged.decode()), valid=False)
    run(dict(ws, host="home.test,DNS:other.test"), "generate", valid=False)
    run(dict(hy, password="short"), valid=False)
    run(dict(reality, short_id="xz"*8), valid=False)
    run(dict(reality, public_key="A"*43), valid=False)
    run(dict(reality, private_key=reality["private_key"]+"="), valid=False)
    print("PASS malformed or mismatched credentials rejected")

    inbounds, outbounds = [], []
    for port, item in enumerate((ws, hy, reality), 41300):
        kind = item["type"]
        options = dict(type="hysteria2" if kind == "hysteria2" else "vless")
        if kind == "ws":
            options["transport"] = dict(type="ws", path="/connect")
        user = dict(password=item["password"]) if kind == "hysteria2" else dict(uuid=item["uuid"])
        if kind == "reality":
            user.update(flow="xtls-rprx-vision")
            tls = dict(enabled=True, server_name="www.example.org")
            server = dict(tls, reality=dict(enabled=True, handshake=dict(server="127.0.0.1", server_port=443),
                                          private_key=item["private_key"], short_id=[item["short_id"]]))
            client = dict(tls, utls=dict(enabled=True, fingerprint="chrome"),
                          reality=dict(enabled=True, public_key=item["public_key"], short_id=item["short_id"]))
        else:
            server = dict(enabled=True, certificate=[item["certificate"]], key=[item["key"]])
            client = dict(enabled=True, server_name=item["host"], certificate_public_key_sha256=[item["pin"]])
        inbounds.append(dict(options, listen="127.0.0.1", listen_port=port, users=[dict(user, name="test")], tls=server))
        outbounds.append(dict(options, server="127.0.0.1", server_port=port, tls=client, **user))
    config = root/"check.json"
    config.write_text(json.dumps(dict(inbounds=inbounds, outbounds=outbounds)))
    sp.run([EXE, "check", "-c", config], check=True, timeout=30)
    print("PASS sing-box check for matching Reality, WS and Hysteria2 inbounds/outbounds")
