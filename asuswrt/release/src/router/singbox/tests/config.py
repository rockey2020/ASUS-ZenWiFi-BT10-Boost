#!/usr/bin/env python3
"""Test the real validator against a native sing-box and an isolated filesystem."""
import json
import os
from pathlib import Path
import shlex
import stat
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
EXE = Path(sys.argv[1]).resolve(strict=True)
assert "1.14.10" in sp.check_output([EXE, "version"], text=True)
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root/"var/run").mkdir(parents=True)
    (root/"jffs").mkdir()
    profile = root/"jffs/bt10-singbox/profile.json"
    runtime = root/"var/run/bt10-singbox/config.json"
    flags = os.environ.get("JSON_C_FLAGS")
    if not flags:
        flags = sp.check_output(["pkg-config","--cflags","--libs","json-c"], text=True)
    cli = root/"test"
    sp.run(["cc","-Wall","-Wextra","-Werror","-std=gnu99",f'-DSB_ROOT="{root}"',
            f'-DSB_BINARY="{EXE}"',HERE/"config.c",HERE.parent/"config.c",
            "-o",cli,*shlex.split(flags)], check=True)

    def request(req="get", expected=True, notify=0):
        data = json.dumps(req) if isinstance(req,dict) else req
        event, output = sp.check_output([cli,data],text=True).split("\n",1)
        obj = json.loads(output)
        assert obj["ok"] is expected and int(event)==notify, (data,output,event)
        return obj

    assert request()["enabled"] is False
    request({"action":"start"},False)
    base = dict(server="proxy.example.org",server_port=443)
    password = 'private-secret-123'
    uuid = "e90dfacb-84ff-4369-8c96-a22cb4bda7ed"
    tls = dict(enabled=True,server_name="proxy.example.org")
    valid = [
        dict(type="socks",version="5",username="test",password=password),
        dict(type="http",tls=tls),
        dict(type="shadowsocks",method="aes-128-gcm",password=password),
        dict(type="vmess",uuid=uuid,security="auto",alter_id=0),
        dict(type="vless",uuid=uuid,tls=tls,transport={"type":"ws","path":"/app","headers":{"Host":"proxy.example.org"}}),
        dict(type="trojan",password=password,tls=tls),
        dict(type="hysteria2",password=password,tls=tls)
    ]
    req = dict(action="check",mode="both",enabled=True,port=7890)
    for node in valid:
        request(dict(req,outbound={**base,**node}))
    assert not profile.exists() and not runtime.exists()
    print("PASS all 7 outbound types accepted by sing-box check without saving")

    for mode, bits in [("mixed",1),("transparent",2),("both",3)]:
        node = {**base,**valid[0]}
        req.update(action="save", mode=mode, outbound=node)
        request(req,notify=1)
        assert sp.check_output([cli,"settings"],text=True).strip()==f"1 {bits} 7890"
        sp.run([cli,"render"],check=True)
        config = json.loads(runtime.read_bytes())
        sp.run([EXE,"check","-c",runtime],check=True)
        assert [x["type"] for x in config["inbounds"]] == [
            typ for typ,bit in (("mixed",1),("tproxy",2)) if bit&bits]
        assert all(x["bind_interface"]=="br0" for x in config["inbounds"])
        assert config["dns"]["servers"] == [dict(type="udp",tag="adguard",server="127.0.0.1",server_port=53)]
        assert config["route"]["default_domain_resolver"]=="adguard"
        assert config["route"]["rules"][0]==dict(port=[53,853],action="reject")
        for f in (profile,runtime):
            assert stat.S_IMODE(f.stat().st_mode)==0o600
            assert stat.S_IMODE(f.parent.stat().st_mode)==0o700
    print("PASS mixed / transparent / both, private profiles, br0 and AGH")

    assert not request()["failed"]
    (runtime.parent/"failed").touch()
    assert request()["failed"]
    (runtime.parent/"failed").unlink()
    masked = request()["outbound"]
    assert masked["password"]=="********" and password not in json.dumps(masked)
    request(dict(req,outbound=masked),notify=1)
    assert json.loads(profile.read_bytes())["outbound"]["password"]==password
    saved = profile.read_bytes()
    for bad in [dict(masked,server="elsewhere.example.org"), dict(masked,username="other"),
                dict(masked,server_port=1080),dict(masked,type="http"),
                dict(node,server="bad\nname"),dict(node,server_port=-1),
                dict(node,type="direct"),dict(node,tls={"enabled":True,"insecure":True}),
                dict(node,detour="direct"),dict(node,domain_resolver="external"),
                dict(node,bind_interface="wan"),dict(node,version="bad"),
                dict(node,password="abc\u0000def"),dict(node,server_port=True)]:
        request(dict(req,outbound=bad),False)
    for bad in [dict(req,port=port) for port in (53,8080,8443,17890,17300,65536)] + [
                dict(req,mode="invalid"),dict(req,route={}),dict(req,dns={}),
                dict(req,enabled="false"),dict(req,action="exec"),"{}trash", " "*12289]:
        request(bad,False)
    assert profile.read_bytes()==saved
    assert not list(runtime.parent.glob("check.*"))
    for action,event in [("stop",-1),("start",1),("restart",1),("stop",-1)]:
        request({"action":action},notify=event)
        assert request()["enabled"] is (event==1)
    assert sp.run([cli,"render"]).returncode
    print("PASS masks, forbidden options, conflicts, invalid input, atomic rollback, start/stop/restart")
