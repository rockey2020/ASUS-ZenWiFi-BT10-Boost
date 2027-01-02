#!/usr/bin/env python3
"""Test the real validator against a native sing-box and an isolated filesystem."""
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
EXE = Path(sys.argv[1]).resolve(strict=True)
version = sp.check_output([EXE, "version"], text=True).splitlines()[0]
stable = re.fullmatch(r"sing-box version (\d+)\.(\d+)\.(\d+)", version)
assert stable and tuple(map(int, stable.groups())) >= (1, 14, 10), version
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
            f'-DSB_BINARY="{EXE}"',f'-DSB_GEO_DIR="{HERE.parent / "geo/rules"}"',
            f'-DSB_FEEDS_DIR="{HERE.parent / "feeds"}"',
            "-include", HERE/"mock_entry.h", HERE/"config.c",HERE.parent/"config.c",
            "-o",cli,*shlex.split(flags), "-lssl", "-lcrypto"], check=True)

    def request(req="get", expected=True, notify=0):
        data = json.dumps(req) if isinstance(req,dict) else req
        event, output = sp.check_output([cli,data],text=True).split("\n",1)
        obj = json.loads(output)
        assert obj["ok"] is expected and int(event)==notify, (data,output,event)
        return obj

    def dns_mode():
        return int(sp.check_output([cli,"dns_mode"]))
    assert request()["enabled"] is False and dns_mode()==0
    assert request()["mode"]=="both" and not profile.exists()
    request({"action":"start"},False)
    base = dict(server="proxy.example.org",server_port=443)
    password = 'private-secret-123'
    uuid = "e90dfacb-84ff-4369-8c96-a22cb4bda7ed"
    tls = dict(enabled=True,server_name="proxy.example.org")
    retired = [
        dict(type="socks",version="5",username="test",password=password),
        dict(type="http",tls=tls),
        dict(type="shadowsocks",method="aes-128-gcm",password=password),
        dict(type="vmess",uuid=uuid,security="auto",alter_id=0),
        dict(type="trojan",password=password,tls=tls),
    ]
    valid = [
        dict(type="vless",uuid=uuid,tls=tls,transport={"type":"ws","path":"/app","headers":{"Host":"proxy.example.org"}}),
        dict(type="hysteria2",password=password,tls=tls)
    ]
    req = dict(action="check",mode="both",enabled=True,port=7890)
    for node in valid:
        request(dict(req,outbound={**base,**node}))
    assert not profile.exists() and not runtime.exists()
    profile.parent.mkdir(mode=0o700)
    for retired_node in retired:
        old_peer = dict(retired_node,server="192.0.2.10",server_port=443)
        for action in ("save","test","check"):
            request(dict(req,action=action,outbound=old_peer),False)
            request(dict(req,action=action,outbound={**base,**valid[0]},relay=old_peer),False)
        assert not profile.exists()
        profile.write_text(json.dumps(dict(mode="both",enabled=True,port=7890,outbound=old_peer)))
        profile.chmod(0o600)
        saved = profile.read_bytes()
        status = request()
        assert not status.get("unreadable") and password not in json.dumps(status) and uuid not in json.dumps(status)
        assert request(dict(action="share",target="outbound"))["node"]==old_peer
        request(dict(req,outbound=status["outbound"]))
        assert request(dict(req,id=0,revision=1,relay_id=1,outbound={**base, **valid[0]}),
                       False)["error"] == "Invalid relay selection"
        request(dict(req,action="save",outbound=dict(old_peer,server="192.0.2.11")),False)
        assert profile.read_bytes()==saved
        sp.run([cli,"render"],check=True)
        sp.run([EXE,"check","-c",runtime],check=True)
        request(dict(action="stop"),notify=-1)
        request(dict(action="delete",id=1))
        assert request()["nodes"]==[]
        profile.unlink()
    print("PASS only VLESS/Hysteria 2 drafts, existing five legacy protocols still readable and runnable")

    for mode, bits in [("mixed",1),("transparent",2),("both",3)]:
        node = {**base,**valid[-1]}
        req.update(action="save", mode=mode, outbound=node)
        request(req,notify=1)
        assert request()["mode"]==mode
        assert sp.check_output([cli,"settings"],text=True).strip()==f"1 {bits} 7890"
        sp.run([cli,"render"],check=True)
        config = json.loads(runtime.read_bytes())
        sp.run([EXE,"check","-c",runtime],check=True)
        clients = [x for x in config["inbounds"] if x["type"] != "direct"]
        assert [x["type"] for x in clients] == [
            typ for typ,bit in (("mixed",1),("tproxy",2)) if bit&bits]
        assert all(x["bind_interface"]=="br0" for x in clients)
        tunnels = [x for x in config["inbounds"] if x["type"] == "direct"]
        assert len(tunnels) == 4
        for i, host in enumerate(["dns.cloudflare.com", "dns.google", "doh.opendns.com", "family.adguard-dns.com"]):
            assert tunnels[i] == dict(type="direct", tag=f"doh-{i}", network="tcp",
                                      listen="127.0.0.1", listen_port=17891+i, bind_interface="lo",
                                      override_address=host, override_port=443)
        entry = {node["server"]: ["192.0.2.1"]}
        assert json.loads(profile.read_bytes())["entry"] == entry
        assert config["dns"]["servers"] == [
            dict(type="udp",tag="adguard",server="127.0.0.1",server_port=53),
            dict(type="hosts", tag="entry", predefined=entry)]
        assert config["dns"]["final"] == "adguard"
        assert config["outbounds"][0]["domain_resolver"] == "entry"
        assert config["route"]["default_domain_resolver"]=="adguard"
        assert config["route"]["rules"][0] == dict(inbound=[x["tag"] for x in tunnels],
                                                   action="route", outbound="proxy")
        assert config["route"]["rules"][1]==dict(port=[53,853],action="reject")
        for f in (profile,runtime):
            assert stat.S_IMODE(f.stat().st_mode)==0o600
            assert stat.S_IMODE(f.parent.stat().st_mode)==0o700
    print("PASS mixed / transparent / both, private profiles, br0, AGH and four loopback-only DoH tunnels")

    assert not request()["failed"]
    (runtime.parent/"failed").touch()
    assert request()["failed"]
    (runtime.parent/"failed").unlink()
    masked = request()["outbound"]
    assert masked["password"]=="********" and password not in json.dumps(masked)
    request(dict(req,outbound=masked),notify=1)
    assert json.loads(profile.read_bytes())["nodes"][0]["outbound"]["password"]==password
    saved = profile.read_bytes()
    # A corrupt snapshot must not route a boot-time or watchdog lookup
    # through the very DoH tunnel whose endpoint it would have to resolve.
    for invalid in ([], ["0.0.0.0"], ["::"], ["proxy.example.org"], ["192.0.2.1"]*17):
        profile.write_text(json.dumps(dict(json.loads(saved), entry={node["server"]: invalid})))
        assert sp.run([cli,"render"]).returncode
    profile.write_bytes(saved)
    assert dns_mode()==1
    profile.unlink()
    assert dns_mode()==-1 and request()["enabled"]
    profile.write_bytes(saved)
    profile.chmod(0o600)
    assert dns_mode()==1
    for port in (53,853):
        request(dict(req, outbound=dict(node,server_port=port)),False)
        request(dict(req, relay=dict(node,server="192.0.2.18",server_port=port)),False)
    for version in ("4","4a"):
        socks4={**base, **retired[0], "version":version}
        request(dict(req,outbound=socks4),False)
        request(dict(req,relay=dict(socks4,server="192.0.2.18")),False)
        incompatible=json.loads(saved)
        incompatible["nodes"][0]["outbound"]=socks4
        profile.write_text(json.dumps(incompatible))
        assert dns_mode()==1 and sp.run([cli,"render"]).returncode
        profile.write_bytes(saved)
    print("PASS SOCKS4 local-lookup exit and relay rejected, including existing active profile")
    for ip in ("127.0.0.1", "::ffff:127.0.0.1"):
        for port in (17891, 17892, 17893, 17894):
            request(dict(req, outbound=dict(node, server=ip, server_port=port)), False)
    for bad in [dict(masked,server="elsewhere.example.org"), dict(masked,username="other"),
                dict(masked,server_port=1080),dict(masked,type="http"),
                dict(node,server="bad\nname"),dict(node,server_port=-1),
                dict(node,type="direct"),dict(node,tls={"enabled":True,"insecure":True}),
                dict(node,detour="direct"),dict(node,domain_resolver="external"),
                dict(node,server="unresolvable.test"),
                dict(node,bind_interface="wan"),dict(node,version="bad"),
                dict(node,password="abc\u0000def"),dict(node,server_port=True)]:
        request(dict(req,outbound=bad),False)
    for bad in [dict(req,port=port) for port in (53,8080,8443,17890,17300,65536)] + [
                dict(req,mode="invalid"),dict(req,route={}),dict(req,dns={}),
                dict(req,entry={"proxy.example.org":["192.0.2.2"]}),
                dict(req,enabled="false"),dict(req,action="exec"),"{}trash", " "*12289]:
        request(bad,False)
    assert profile.read_bytes()==saved
    assert not list(runtime.parent.glob("check.*"))
    for action,event in [("stop",-1),("start",1),("restart",1),("stop",-1)]:
        request({"action":action},notify=event)
        assert request()["enabled"] is (event==1)
    assert sp.run([cli,"render"]).returncode
    print("PASS masks, forbidden options, conflicts, invalid input, atomic rollback, start/stop/restart")

    # Explicit export is per-node. Status and error responses must never
    # expose either saved credential, even if the other endpoint is missing.
    relay = dict(type="hysteria2",tls=tls,server="relay.example.org",
                 server_port=1080,password="relay-secret-456")
    def share(target, ok=True):
        return request({"action":"share","target":target},ok)
    assert share("outbound")["node"] == node
    share("relay",False)
    for invalid in [{"action":"share"}, {"action":"share","target":"profile"},
                    {"action":"share","target":"outbound","other":True},
                    {"action":"result","id":0}, {"action":"result","id":42}]:
        obj = request(invalid,False)
        assert password not in json.dumps(obj)
    request(dict(req,relay=relay,outbound=masked),False)
    assert not request()["enabled"]
    chain = dict(req,relay=relay)
    for out in valid:
        request(dict(chain,action="check",outbound={**base,**out}))
    for first in valid:
        request(dict(chain,action="check",relay={**base,**first,"server":"relay.example.org"}))
    request(chain,notify=1)
    saved = profile.read_bytes()
    reply = request()
    for secret in (password,relay["password"]):
        assert secret not in json.dumps(reply)
    assert reply["outbound"]["password"] == reply["relay"]["password"] == "********"
    assert share("relay")["node"] == relay and share("outbound")["node"] == node
    sp.run([cli,"render"],check=True)
    current = json.loads(runtime.read_bytes())
    exit_node, via, exit_udp, via_udp = current["outbounds"]
    assert exit_node == dict(node,tag="proxy",detour="relay",domain_resolver="entry")
    assert via == dict(relay,tag="relay",domain_resolver="entry")
    assert exit_udp == dict(node,tag="proxy-udp",detour="relay-udp",domain_resolver="entry")
    assert via_udp == dict(relay,tag="relay-udp",domain_resolver="entry",routing_mark=65536)
    assert current["dns"]["servers"][1]["predefined"] == {
        node["server"]: ["192.0.2.1"], relay["server"]: ["192.0.2.2"]}
    assert current["route"]["final"] == "proxy"
    assert current["dns"]["final"] == "adguard"
    again = dict(chain,outbound=reply["outbound"],relay=reply["relay"])
    for bad in [dict(again,relay=dict(relay,server="other.test")), dict(chain,relay=node),
                dict(chain,relay=None),dict(chain,relay={}),dict(chain,relay=dict(relay,detour="proxy")),
                dict(chain,relay=dict(relay,domain_resolver="dns")),
                dict(chain,relay=dict(reply["relay"],server_port=80)),
                dict(chain,relay=dict(relay,type="http"),outbound={**base,**valid[-1]})]:
        result = request(bad,False)
        assert password not in json.dumps(result) and relay["password"] not in json.dumps(result)
    assert profile.read_bytes()==saved
    request(dict(again,relay=dict(reply["relay"],tag="new name")),notify=1)
    assert share("relay")["node"]["password"] == relay["password"]
    request(dict(req,outbound=masked),notify=1)
    sp.run([cli,"render"],check=True)
    assert "relay" not in request()
    assert json.loads(runtime.read_bytes())["outbounds"] == [
        dict(node,tag="proxy",domain_resolver="entry"),
        dict(node,tag="proxy-udp",domain_resolver="entry",routing_mark=65536),
    ]
    share("relay",False)
    print("PASS isolated node export, two relay and exit protocols, masked reuse, route guards and relay removal")

    # First read after upgrading a real R2 file must not rewrite JFFS, and
    # adding a standby must not change the watchdog's runtime generation.
    legacy = dict(chain)
    del legacy["action"]
    profile.write_text(json.dumps(legacy))
    original = profile.read_bytes()
    old = request()
    assert old["revision"] == old["active"] == 1 and len(old["nodes"]) == 1
    assert old["routing"] == dict(enabled=False, fallback=-1, rules=[])
    assert old["nodes"][0]["relay"]["password"] == "********"
    assert profile.read_bytes() == original and len(set(old["regions"])) == 250
    # An enabled R8 or legacy domain profile without a saved entry must
    # fail closed at boot. An explicit stop and start acquires the addresses.
    assert sp.run([cli,"render"]).returncode and profile.read_bytes() == original
    request({"action":"stop"},notify=-1)
    request({"action":"start"},notify=1)
    sp.run([cli,"render"],check=True)
    assert set(json.loads(profile.read_bytes())["entry"]) == {node["server"],relay["server"]}
    # Numeric peers can render immediately, even in a pre-upgrade profile.
    legacy.update(outbound=dict(node, server="192.0.2.1"), relay=dict(relay, server="192.0.2.2"))
    profile.write_text(json.dumps(legacy))
    sp.run([cli,"render"],check=True)
    before = runtime.read_bytes()
    assert all("domain_resolver" not in ob for ob in json.loads(before)["outbounds"])
    print("PASS legacy hostname fail-closed, stop/start migration and numeric peer startup")
    standby = dict(req, id=0, revision=1, outbound=dict(node,server="other.test",password="second"))
    second = request(standby)["id"]
    assert second == 2 and request()["active"] == 1
    assert json.loads(profile.read_bytes())["generation"] == 1
    sp.run([cli,"render"],check=True)
    assert runtime.read_bytes() == before
    stored = profile.read_bytes()
    for invalid in [standby, dict(req, id=None, revision=2), dict(req, id=1, revision=None),
                    dict(req, id=1), dict(req, revision=2), dict(req,id=2,revision=2,outbound=masked),
                    dict(action="delete", id=1, revision=2),dict(action="select",id=9,revision=2)]:
        request(invalid,False)
    assert profile.read_bytes() == stored and "second" not in json.dumps(request())
    assert request(dict(action="share",id=2,target="outbound",revision=2))["node"] == standby["outbound"]
    print("PASS read-only upgrade, stable standby generation, ID isolation and stale/null request rejection")

    policy = dict(enabled=True,fallback=-1,rules=[dict(country="CN",target=0),dict(country="JP",target=2)])
    def routes(rev, **changes):
        return dict(action="routing",revision=rev,routing={**policy, **changes})
    for invalid in [routes(2,boost=[dict(source="dw-cn",target=2)]),routes(2,fallback=99),routes(2,rules=policy["rules"]*2),
                    routes(2,rules=[dict(country=c,target=0) for c in old["regions"][:65]]),
                    routes(2,rules=[dict(country="JP",target=9)]),
                    routes(2,rules=[dict(country="..",target=-1)]),routes(2,enabled=1)]:
        request(invalid,False)
    assert profile.read_bytes() == stored
    # Each rejected edit must leave DNS, the running generation, and JFFS untouched.
    assert sp.check_output([cli,"bypass"]) == b""
    devices = [f"02:00:00:00:01:{i:02X}" for i in range(65)]
    for bad in (False, {}, [None], devices, ["00:00:00:00:00:00"], ["01:02:03:04:05:06"],
                ["ff:ff:ff:ff:ff:ff"], ["02:00:00:00:00"], ["02:00:00:00:00:0g"],
                [devices[0]+"\n"], [devices[1]+"\x00"], [devices[12],devices[12].lower()]):
        assert request(routes(2,bypass=bad), False)["error"] == "Invalid device list"
    def custom(value, target=0):
        return dict(value=value, target=target)
    for invalid in ("", " ", ".com", "example", "a..org", "bad-.com", "-test.org", "a.123",
                    "a"*64+".com", "bad.example:443", "http://a.org", "a.org/b", "*", "*.test",
                    "a.org\0b", "127.300.0.1", "1.2.3.4/0", "8.8.8.1/24", "9.8.0.0/016",
                    "8.0.0.0/-1", "8.0.0.0/33", "2001:db8::/129", "::/0", "2001::1/64",
                    "::ffff:10.0.0.1", "fe80::1%br0", "a::/64/128", "1.1.1.1/", None):
        assert request(routes(2,custom=[custom(invalid)]),False)["error"]=="Invalid custom rule"
    for invalid in ({}, [False], [custom("a.org",True)], [custom("a.org",2)],
                    [custom("x.org", -2)], [dict(custom("a.org"),action="route")],
                    [custom("x.org"),custom("X.ORG.",-1)], [custom("8.8.8.8"),custom("8.8.8.8/32")],
                    [custom("2001::1/128"),custom("2001:0::1")],
                    [custom(f"x{i}.com") for i in range(65)]):
        assert request(routes(2,custom=invalid),False)["error"]=="Invalid custom rule"
    assert profile.read_bytes()==stored and dns_mode()==1
    print("PASS reject invalid or duplicate MAC, suffix, IPv4/IPv6 networks and unsafe policy targets")

    custom_list=[custom("Video.Test."),custom("2001:0:0::/48",-1),custom("8.8.8.8/32")]
    request(routes(2,enabled=False,bypass=[devices[12].lower()],custom=custom_list),notify=1)
    assert request()["routing"]["custom"]==[custom("video.test"),custom("2001::/48",-1),custom("8.8.8.8")]
    assert request()["routing"]["bypass"]==[devices[12]]
    assert sp.check_output([cli,"bypass"],text=True).strip()==devices[12]
    sp.run([cli,"render"],check=True)
    rendered=json.loads(runtime.read_bytes())
    assert "rule_set" not in rendered["route"] and rendered["route"]["final"]=="proxy"
    assert [x["tag"] for x in rendered["outbounds"]].count("direct")==1
    matching=rendered["route"]["rules"]
    assert matching[0]["inbound"]==["doh-0","doh-1","doh-2","doh-3"]
    assert matching[0]["outbound"]=="proxy"  # non-mux node reuses proxy
    assert not any(x["tag"]=="proxy-dns" for x in rendered["outbounds"])
    assert [r["action"] for r in matching[1:5]]==["reject","resolve","reject","reject"]
    if any(x["type"]=="tproxy" for x in rendered["inbounds"]):
        assert matching[5] == dict(inbound="tproxy", network="tcp", action="sniff", sniffer=["http","tls"], timeout="100ms")
        assert matching[6] == dict(inbound="tproxy", network="udp", port=[443], action="sniff", sniffer=["quic"], timeout="100ms")
        custom_slice = matching[7:-2]
    else:
        custom_slice = matching[5:-2]
    assert [r["outbound"] for r in custom_slice] == ["direct", "proxy", "proxy-udp", "proxy", "direct"]
    assert matching[-2:] == [
        dict(network="udp", port=[443], action="route", outbound="proxy"),
        dict(network="udp", action="route", outbound="proxy-udp"),
    ]
    request(routes(2,custom=[]),False)
    request(routes(3),notify=1)  # Cached old UI only changes regions.
    assert request()["routing"]["bypass"]==[devices[12]]
    assert len(request()["routing"]["custom"])==3
    request(routes(4,bypass=[],custom=[]),notify=1)
    assert sp.check_output([cli,"bypass"])==b""
    sp.run([cli,"render"],check=True)
    assert "sniff" not in runtime.read_text()
    large=[custom(f"{i:02d}." + ("a"*61+".")*4+"io") for i in range(64)]
    request(routes(5,bypass=devices[:64],custom=large),notify=1)
    assert len(request()["routing"]["custom"])==64
    assert sp.check_output([cli,"bypass"],text=True).splitlines()==devices[:64]
    damaged=json.loads(profile.read_bytes())
    damaged["routing"]["bypass"][0]="invalid"
    profile.write_text(json.dumps(damaged))
    assert request()["unreadable"] and dns_mode()==-1
    assert sp.run([cli,"render"]).returncode and sp.run([cli,"bypass"]).returncode
    profile.write_bytes(stored)
    print("PASS device and custom policies persist, normalize, clear, survive legacy edits and fail closed")
    request(routes(2),notify=1)
    sp.run([cli,"render"],check=True)
    actual = json.loads(runtime.read_bytes())["route"]
    assert [(r["rule_set"], r["outbound"]) for r in actual["rules"] if "rule_set" in r and "network" not in r] == [
        ("JP","proxy-2"), ("dw-proxy","proxy"), ("CN","direct"),
        ("dw-cn","direct"), ("dw-cnip","direct"), ("ls-cn","direct")]
    assert [(r["rule_set"], r.get("port"), r["outbound"]) for r in actual["rules"] if "rule_set" in r and r.get("network") == "udp"] == [
        ("JP", [443], "proxy-2"), ("JP", None, "proxy-2-udp"),
        ("dw-proxy", [443], "proxy"), ("dw-proxy", None, "proxy-udp")]
    assert actual["rules"][-2:] == [
        dict(network="udp", port=[443], action="route", outbound="proxy"),
        dict(network="udp", action="route", outbound="proxy-udp")]
    assert actual["final"] == "proxy"
    request(dict(action="delete",id=2,revision=3),False)
    request(routes(3,enabled=False),notify=1)
    request(dict(action="delete",id=2,revision=4),False)
    request(routes(4,enabled=False,rules=[]),notify=1)
    # A legacy boost must neither change the effective target nor keep
    # a deleted node alive. Reads are non-writing; the next save migrates.
    r10 = json.loads(profile.read_bytes())
    r10["routing"].update(enabled=True, boost=[dict(source="dw-cn",target=2),
                                              dict(source="dw-proxy",target=0)])
    profile.write_text(json.dumps(r10))
    old_bytes = profile.read_bytes()
    assert request()["routing"] == dict(enabled=True, fallback=-1, rules=[])
    sp.run([cli,"render"],check=True)
    clean = json.loads(runtime.read_bytes())
    assert [(r["rule_set"],r["outbound"]) for r in clean["route"]["rules"] if "rule_set" in r and "network" not in r] == [
        ("dw-cn","proxy"), ("dw-cnip","proxy"), ("ls-cn","proxy"), ("dw-proxy","proxy")]
    assert "proxy-2" not in {o["tag"] for o in clean["outbounds"]}
    assert "proxy-2-udp" not in {o["tag"] for o in clean["outbounds"]}
    assert profile.read_bytes() == old_bytes
    request(dict(action="delete",id=2,revision=5))
    assert "boost" not in json.loads(profile.read_bytes())["routing"]
    print("PASS automatic feed targets, non-writing R10 migration and retired node references")
    assert request(dict(standby,revision=6))["id"] == 7
    print("PASS local rule validation, proxy precedence, active and dormant references and monotonic IDs")

    full = json.loads(profile.read_bytes())
    full.update(revision=32,entry={node["server"]:["192.0.2.1"],relay["server"]:["192.0.2.2"]},
                nodes=[dict(id=i,outbound=dict(node,tag=f"node {i}"),relay=relay)
                                   for i in range(1,33)])
    profile.write_text(json.dumps(full))
    assert len(request()["nodes"]) == 32
    # Test atomic deletion against the complete catalog, including highest
    # slot, dormant references and preserving the generation of a running node.
    snapshot = profile.read_bytes()
    ids = list(range(1,33))
    bulk = dict(action="delete_many", revision=32)
    for bad in (None, [], {}, 2, [0], [True], [3.0], ["3"], [None], [2,2], [2,33],
                [2,2147483649], [2,1], ids, ids+[1]):
        request(dict(bulk,ids=bad), False)
    for invalid in [bulk,dict(bulk,id=2),dict(bulk,id=2,ids=[2]),dict(bulk,revision=31,ids=[2]),
                    dict(action="delete_many",ids=[2]),dict(action="delete",ids=[2],revision=32)]:
        request(invalid,False)
    assert profile.read_bytes()==snapshot
    for route in [dict(enabled=False),dict(enabled=False,rules=[],fallback=2)]:
        request(routes(32,**route),notify=1)
        protected=profile.read_bytes()
        assert request(dict(bulk,revision=33,ids=[32,2]),False)["error"]=="Node is used by routing"
        assert profile.read_bytes()==protected
        profile.write_bytes(snapshot)
    result=request(dict(bulk,ids=[32,3,31]))
    assert result["revision"]==33
    after=json.loads(profile.read_bytes())
    assert after["generation"]==full["generation"] and after["active"]==1 and after["enabled"]
    assert after["nodes"]==[item for item in full["nodes"] if item["id"] not in (32,3,31)]
    request(dict(bulk,ids=[2]),False)
    profile.write_bytes(snapshot)
    request(dict(action="stop",revision=32),notify=-1)
    request(dict(bulk,revision=33,ids=[1,2]),False)
    assert request(dict(bulk,revision=33,ids=ids))["revision"]==34
    status=request()
    assert not status["nodes"] and status["active"]==0 and not status["enabled"]
    assert status["mode"]==full["mode"] and status["port"]==full["port"] and dns_mode()==0
    profile.write_bytes(snapshot)
    print("PASS fresh both, stored modes, atomic batch delete, running/active, dormant and fallback protection")
    request(dict(standby,revision=32),False)
    request(routes(32,rules=[dict(country=c,target=i%32+1) for i,c in enumerate(old["regions"][:64])],
                   fallback=0),notify=1)
    sp.run([cli,"render"],check=True)
    full = json.loads(runtime.read_bytes())
    assert len(full["outbounds"]) == 129 and len(full["route"]["rule_set"]) == 64 + 4
    profile.write_text('{"nodes":[]}')
    assert request()["unreadable"] and dns_mode()==-1
    request(req,False)
    request({"action":"stop"},notify=-1)
    assert dns_mode()==0 and not request()["enabled"]
    (runtime.parent/"dns-stopped").unlink()
    assert dns_mode()==-1
    print("PASS first-hop DNS ports, lost profile, damaged profile explicit stop and reboot guard")
    assert profile.read_text() == '{"nodes":[]}'
    print("PASS 32 relay pairs, 64 rules and protection against overwriting an unreadable profile")

    # Regional wan_direct live sing-box run -c survival test:
    # 1) Empty custom rules: routing_mark=131072 passes Start() without InitializeDetour
    #    crash, and NO tproxy sniff is injected (avoids 300ms wait on server-first TCP).
    # 2) Custom domain rules: single tproxy sniff is injected strictly before resolve.
    profile.write_bytes(snapshot)
    (root / "tmp").mkdir(exist_ok=True)
    (root / "tmp/resolv.dnsmasq").write_text(
        "# lan_net=192.168.123.1/255.255.255.0\n"
        "# wan_ip=192.168.8.33\n"
        "# wan_gw=192.168.8.1\n"
        "# wan_net=192.168.8.33/255.255.255.0\n"
        "server=192.168.8.33\n"
        "server=192.168.123.88\n"
        "server=192.168.8.1\n",
        encoding="utf-8",
    )
    request(routes(32, enabled=True, fallback=-1,
                   rules=[dict(country="CN", target=0)], custom=[]), notify=1)
    sp.run([cli, "render"], check=True)
    reg_cfg = json.loads(runtime.read_bytes())
    sp.run([EXE, "check", "-c", runtime], check=True)
    wan_srvs = [s for s in reg_cfg["dns"]["servers"] if s.get("tag") == "wan_direct"]
    assert len(wan_srvs) == 1, reg_cfg["dns"]["servers"]
    assert wan_srvs[0]["server"] == "192.168.8.1", wan_srvs[0]
    assert wan_srvs[0].get("routing_mark") == 131072 and "detour" not in wan_srvs[0], wan_srvs[0]
    rrules = reg_cfg["route"]["rules"]
    sniff_idxs = [i for i, r in enumerate(rrules) if r.get("action") == "sniff" and r.get("inbound") == "tproxy"]
    resolve_idxs = [i for i, r in enumerate(rrules) if r.get("action") == "resolve"]
    assert len(sniff_idxs) == 0 and len(resolve_idxs) == 1 and "server" not in rrules[resolve_idxs[0]], (sniff_idxs, resolve_idxs)
    # Run the REAL sing-box binary (not just check!) to prove Start() succeeds and stays alive.
    run_cfg = json.loads(json.dumps(reg_cfg))
    run_cfg["inbounds"] = [
        {"type": "mixed", "tag": "mixed", "listen": "127.0.0.1", "listen_port": 0},
        *[ib for ib in run_cfg["inbounds"] if ib.get("type") == "direct"],
    ]
    run_path = root / "var/run/bt10-singbox/run-test.json"
    run_path.write_text(json.dumps(run_cfg), encoding="utf-8")
    proc = sp.Popen([str(EXE), "run", "-c", str(run_path)], stdout=sp.PIPE, stderr=sp.PIPE, text=True)
    try:
        try:
            out, err = proc.communicate(timeout=1.5)
            raise AssertionError(f"sing-box run exited prematurely rc={proc.returncode}:\nSTDOUT:\n{out}\nSTDERR:\n{err}")
        except sp.TimeoutExpired:
            pass
    finally:
        proc.terminate()
        try:
            proc.communicate(timeout=5)
        except sp.TimeoutExpired:
            proc.kill()
            proc.communicate()

    # IP-only custom rules also must NOT inject tproxy sniff.
    request(routes(33, enabled=True, fallback=-1,
                   rules=[dict(country="CN", target=0)], custom=[custom("8.8.8.8", 0)]), notify=1)
    sp.run([cli, "render"], check=True)
    ip_cfg = json.loads(runtime.read_bytes())
    sp.run([EXE, "check", "-c", runtime], check=True)
    assert not any(r.get("action") == "sniff" for r in ip_cfg["route"]["rules"])

    # Custom domain rules MUST inject narrowed TCP + UDP/443 tproxy sniff rules strictly before resolve.
    request(routes(34, enabled=True, fallback=-1,
                   rules=[dict(country="CN", target=0)], custom=[custom("cn.example.test", 0)]), notify=1)
    sp.run([cli, "render"], check=True)
    dom_cfg = json.loads(runtime.read_bytes())
    sp.run([EXE, "check", "-c", runtime], check=True)
    drules = dom_cfg["route"]["rules"]
    dsniff = [i for i, r in enumerate(drules) if r.get("action") == "sniff" and r.get("inbound") == "tproxy"]
    dres = [i for i, r in enumerate(drules) if r.get("action") == "resolve"]
    assert len(dsniff) == 2 and len(dres) == 1 and max(dsniff) < dres[0], (dsniff, dres)
    assert drules[dsniff[0]] == dict(inbound="tproxy", network="tcp", action="sniff", sniffer=["http", "tls"], timeout="100ms")
    assert drules[dsniff[1]] == dict(inbound="tproxy", network="udp", port=[443], action="sniff", sniffer=["quic"], timeout="100ms")
    print("PASS Regional wan_direct routing_mark=131072 + no empty-custom sniff + narrowed custom-domain sniff before resolve + live run")
