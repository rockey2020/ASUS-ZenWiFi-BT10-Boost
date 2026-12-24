// Run with Node 18+. Exercise the firmware's actual import and QR/link codec
// independently of the browser tests, without a server, a camera or a network.
"use strict";
const fs = require("node:fs");
const assert = require("node:assert/strict");
const www = __dirname + "/../../www/";
const js = fs.readFileSync(www + "js/singbox.js", "utf8");
const page = fs.readFileSync(www + "Advanced_SingBox.asp", "utf8");
function part(start, end = "\n    }") {
    const a = js.indexOf(start), b = js.indexOf(end, a);
    assert.ok(a >= 0 && b > a, start);
    return js.slice(a, end === "\n    }" ? b + end.length : b);
}
function el(id) {
    const html = page.split('id="sb-' + id + '"')[1].split("</select>")[0];
    const options = Array.from(html.matchAll(/<option(?: value="([^"]*)")?>([^<]*)<\/option>/g),
        ([,v, label]) => ({value:v ?? label}));
    return {options};
}
const codec = new Function("el", [
    '"use strict"; const exit = {}, importer = exit;',
    ...["mask", "uuidType", "optionalAuth", "supportsWS", "tlsOnly"].map(k => part("const " + k + " =", "\n")),
    part("function requireValue("), part("function sameValue("),
    part("function base64(text)", 'const dialog = el("dialog")'),
    part("function completeLink("), part("function clientLink("),
    "return {importNode, validateNode, completeLink, clientLink, NeedCertificate};"
].join("\n"))(el);
const {importNode, validateNode, completeLink, clientLink, NeedCertificate} = codec;
const json = node => importNode(JSON.stringify(node));
const valid = {
    type:"vless", uuid:"e90dfacb-84ff-4369-8c96-a22cb4bda7ed", server:"exit.example", server_port:443,
    tag:"香港 #1 ? + / s% &", tls:{enabled:true, server_name:"sni.example", alpn:["h2","http/1.1"]}
};
const hy = {
    type:"hysteria2", server:"2001:db8::1", server_port:8443, tag:"中转",
    password:"user:p:#? @ 中国 + /%25", tls:{enabled:true, alpn:["h3"]}
};
const raw = "vless://" + valid.uuid + "@exit.example:443?";
const rawHy = "hy2://user:p%40ss@[2001:db8::1]:";
const extra = data => Buffer.from(typeof data === "string" ? data : JSON.stringify(data)).toString("base64url");
function roundtrip(node) {
    const input = structuredClone(node);
    const text = completeLink(node);
    assert.deepEqual(node, input, "share must not mutate the saved profile");
    assert.deepEqual(json(node), node);
    assert.deepEqual(importNode(text), node);
    assert.equal(completeLink(json(importNode(text))), text);
    const q = new URL(text).searchParams;
    assert.equal(new Set(q.keys()).size, Array.from(q).length);
    return q;
}

assert.equal(roundtrip(valid).get("type"), "tcp");
assert.equal(roundtrip(hy).get("bt10"), null);
const headers = {"X-Value":["Hello + %? #", "北京", ""], "X-Other":"a:b"};
for (const transport of [
    {type:"ws", path:"/web?arg=+&d=1", headers:{Host:"ws.example", ...headers},
        max_early_data:2048, early_data_header_name:"Sec-WebSocket-Protocol"},
    {type:"ws", headers:{host:["ws.example"], "X-Encoded":"{ \"a\": \"b\" }"}},
    {type:"http", path:"/h2", method:"POST", host:["a.example","b.example"], headers,
        idle_timeout:"1m", ping_timeout:"15s"},
    {type:"httpupgrade", path:"/upgrade", host:"ws.example", headers},
    {type:"grpc", service_name:"grpc/+ 中文", permit_without_stream:false, idle_timeout:"2m", ping_timeout:"1s"},
    {type:"quic"}
]) {
    const q = roundtrip({...valid, transport, packet_encoding:"", network:"udp",
        multiplex:{enabled:true, protocol:"smux", max_connections:2, min_streams:5, padding:true}});
    assert.equal(q.get("type"), transport.type);
    assert.equal(q.get("packetEncoding"), "");
    if (transport.type === "http") assert.equal(q.get("host"), "a.example,b.example");
    if (transport.type === "grpc") assert.equal(q.get("serviceName"), transport.service_name);
    if (transport.max_early_data) assert.deepEqual([q.get("ed"), q.get("eh"), q.get("host")],
        ["2048", "Sec-WebSocket-Protocol", "ws.example"]);
    const ext = JSON.parse(Buffer.from(q.get("bt10"), "base64url").toString());
    for (const key of ["uuid","server","server_port","tag","password"]) assert.equal(key in ext, false);
}
for (const packet_encoding of ["xudp", "packetaddr"]) {
    for (const protocol of ["smux", "yamux", "h2mux"]) {
        roundtrip({...valid, packet_encoding, multiplex:{enabled:true, protocol, max_streams:32, padding:false}});
    }
}
const tls = {...valid.tls, min_version:"1.2", max_version:"1.3", handshake_timeout:"2500ms",
    disable_sni:false, cipher_suites:["TLS_ECDHE_RSA_WITH_AES_128_GCM_SHA256"], curve_preferences:["X25519","P256"]};
for (const fingerprint of ["chrome","firefox","safari","edge","ios","android","360","qq","random","randomized"]) {
    roundtrip({...valid, tls:{...tls, utls:{enabled:true, fingerprint}}});
}
const alpn = Array.from({length:31}, (_, i) => "proto+" + i).concat("a".repeat(255));
assert.equal(roundtrip({...valid, tls:{...tls, alpn}}).get("alpn"), alpn.join(","));
const key = Buffer.alloc(32, 25).toString("base64url");
const reality = {...valid, flow:"xtls-rprx-vision", tls:{...valid.tls, utls:{enabled:true, fingerprint:"chrome"},
    reality:{enabled:true, public_key:key, short_id:"aabb"}}};
assert.equal(roundtrip(reality).get("pbk"), key);
for (const withID of [{}, {short_id:""}]) {
    roundtrip({...reality, tls:{...reality.tls, reality:{enabled:true, public_key:key, ...withID}}});
}
const gecko = {...hy, tls:{...tls, alpn:["h3"]}, server_ports:["8443:8443","9000:9200"], hop_interval:"10s",
    hop_interval_max:"1m", network:"tcp", up_mbps:0, down_mbps:2, bbr_profile:"conservative",
    disable_chrome_parrot:true, brutal_debug:false, idle_timeout:"1m", keep_alive_period:"10s",
    stream_receive_window:65536, connection_receive_window:"1 MB", max_concurrent_streams:16,
    initial_packet_size:1280, disable_path_mtu_discovery:false,
    obfs:{type:"gecko", password:"另一个密钥%&+", min_packet_size:500, max_packet_size:1400}};
const hyArgs = roundtrip(gecko);
assert.equal(hyArgs.get("mport"), "8443-8443,9000-9200");
assert.equal(hyArgs.get("obfs-password"), gecko.obfs.password);
roundtrip({...hy, obfs:{type:"salamander", password:"x+y=z"}});
assert.equal(importNode(rawHy + "443").password, "user:p@ss");
assert.equal(importNode("hy2://user:@exit.example").password, "user:");
assert.equal(importNode(rawHy + "8443?ports=8443,9000-9200&hopInterval=10").hop_interval, "10s");
assert.deepEqual(importNode(rawHy + "8443,9000-9200/").server_ports, gecko.server_ports);
assert.deepEqual(importNode(raw + "type=h2&host=a,b&security=tls&alpn=h2,%20http%2F1.1").transport,
    {type:"http", host:["a","b"]});
assert.equal(json({...valid, network:["udp"]}).network, "udp");
assert.equal(json({...valid, network:["tcp","udp"]}).network, undefined);
assert.deepEqual(json({...valid, tls:{enabled:true, alpn:"h2", insecure:false}}).tls, {enabled:true, alpn:["h2"]});
assert.deepEqual(json({...valid, transport:{type:"http", host:"h.example"}}).transport.host, ["h.example"]);
assert.deepEqual(json({...hy, server_ports:"8443:8443"}).server_ports, ["8443:8443"]);

assert.equal(json({...hy, server_port:undefined, server_ports:["8044:8050","8080:8090"]}).server_port, 8044);
const sameHostPair = relay => "bt10://chain?" + new URLSearchParams({v:1,
    outbound:completeLink({...hy,server_ports:["8044:8050"]}), relay:completeLink({...hy,...relay})});
assert.throws(() => importNode(sameHostPair({server_port:444,server_ports:["8050:8051"]})));
assert.throws(() => importNode(sameHostPair({server_port:8046})));
assert.equal(importNode(sameHostPair({server_ports:["8077:8080"]})).relay.server_port, hy.server_port);

const pin = Buffer.alloc(32, 255).toString("base64");
const fingerprint = Array(32).fill("AB").join(":");
for (const node of [valid, hy]) {
    const pinned = {...node, tls:{...node.tls, certificate_public_key_sha256:[pin]}, bt10_cert_sha256:fingerprint};
    const q = roundtrip(pinned);
    assert.equal(q.get("bt10spki"), pin);
    const client = clientLink(pinned, node.type === "vless" ? "standard" : "hy2");
    assert.throws(() => importNode(client), NeedCertificate);
    assert.throws(() => importNode(client, {pin, fingerprint:"other"}));
    assert.deepEqual(importNode(client, {pin, fingerprint}), pinned);
}
const chain = (outbound, relay) => "bt10://chain?" + new URLSearchParams({v:"1", outbound, relay});
const shadowURI = "vless://" + extra(":" + valid.uuid + "@edge.example.net:443") + "?";
const packed = shadowURI + "path=/http-upgrade&remarks=%E6%96%B0%E5%8A%A0%E5%9D%A1" +
    "&obfs=httpupgrade&tls=1&tfo=1&h2=1&udp=1&mux=1&fingerprint=Chrome140";
const shadow = importNode(packed);
assert.deepEqual(shadow, {type:"vless", tag:"新加坡", server:"edge.example.net", server_port:443,
    uuid:valid.uuid, transport:{type:"httpupgrade", path:"/http-upgrade"}, tcp_fast_open:true,
    tls:{enabled:true, alpn:["http/1.1"], utls:{enabled:true, fingerprint:"chrome"}},
    multiplex:{enabled:true, protocol:"h2mux"}});
assert.equal(roundtrip(shadow).get("tfo"), "1");
assert.deepEqual(importNode(chain(completeLink(valid), packed)).relay, shadow);
const ipv6 = Buffer.from("none:" + valid.uuid + "@[2001:db8::2]:8443").toString("base64");
const packed6 = importNode("vless://" + encodeURIComponent(ipv6) + "?tls=1&udp=0&tfo=0&h2=1&mux=0#IPv6");
assert.deepEqual(packed6, {type:"vless", tag:"IPv6", server:"2001:db8::2", server_port:8443,
    uuid:valid.uuid, tls:{enabled:true, alpn:["h2","http/1.1"]}, network:"tcp", tcp_fast_open:false});
assert.equal(roundtrip(packed6).get("tfo"), "0");
for (const invalid of ["invalid:uuid@edge.example:443", ":" + valid.uuid + "@edge.example:443/extra",
    valid.uuid + "@host:443?security=none", valid.uuid + "@host:99999", valid.uuid + "@host:0",
    valid.uuid + "@host:443\n", valid.uuid + "@first@edge.example:443"]) {
    assert.throws(() => importNode("vless://" + extra(invalid)));
}
for (const invalid of ["tls=1&tls=0", "tls=1&security=none", "tls=1&fingerprint=Chrome140&fp=safari",
    "obfs=httpupgrade&type=ws", "tls=1&allowInsecure=1", "tfo=bad", "mux=2", "h2=false", "udp=-1",
    "obfs=quic&tls=1&tfo=1", "obfs=quic&tls=1&h2=1", "tls=0&fingerprint=chrome", "remarks=A#B", "obfs=unsupported",
    "remarks=%0A", "obfs=ws&path=%0A", "tls=1&bt10=" + extra({network:"udp"})]) {
    assert.throws(() => importNode(shadowURI + invalid), Error, invalid);
}
console.log("PASS Shadowrocket VLESS, Base64 and Base64URL endpoints, IPv6, chains, aliases and malformed options");
assert.deepEqual(importNode(chain(completeLink(reality), completeLink(gecko))), {outbound:reality,relay:gecko});
assert.throws(() => importNode(chain(completeLink(valid), completeLink(valid))));
for (const outbound of [hy, {...valid, transport:{type:"quic"}}]) {
    const tcp = {...valid, server:"relay.example", network:"tcp"};
    assert.throws(() => importNode(chain(completeLink(outbound), completeLink(tcp))));
}
assert.throws(() => importNode(chain(completeLink(valid), completeLink({...hy,network:"udp"}))));
const long = {...valid, tls:{enabled:true, alpn:alpn.map((s,i) => String(i) + "#".repeat(250))}};
const both = chain(completeLink(long), completeLink({...long,server:"second.example"}));
assert.ok(both.length > 24576 && both.length < 131072);
assert.deepEqual(importNode(both).outbound, long);
assert.throws(() => importNode("vless://" + "a".repeat(131072)));
for (const old of [
    {type:"socks", version:"5", username:"name", password:"p:ass"},
    {type:"http", username:"test", password:"test"},
    {type:"trojan", password:"one", tls:valid.tls},
    {type:"vmess", uuid:valid.uuid, security:"auto", alter_id:0},
    {type:"shadowsocks", method:"aes-128-gcm", password:"secret"}
]) {
    const legacy = {server:"legacy.example", server_port:445, tag:"旧版", ...old};
    const uri = completeLink(legacy);
    assert.throws(() => json(legacy));
    assert.throws(() => importNode(uri));
    assert.throws(() => importNode(chain(completeLink(valid), uri)));
    assert.throws(() => importNode(chain(uri, completeLink(valid))));
}
console.log("PASS six VLESS transports, TLS, Hysteria hopping, chains, pin proof and legacy exports");

for (const bad of [
    "type=ws&host=a&host=b", "type=ws&host=a&bt10=" + extra({transport:{headers:{host:"b"}}}),
    "type=tcp&host=x", "type=xhttp", "type=kcp", "type=grpc&mode=multi", "type=grpc&path=x",
    "type=quic&security=tls&quicSecurity=aes", "type=quic", "type=ws&ed=1&max_early_data=1",
    "type=ws&ed=-1", "type=ws&ed=1.5", "type=ws&host=%ff", "type=ws&path=%0a",
    "security=none&sni=a", "security=tls&peer=a&serverName=b", "security=tls&allowInsecure=1",
    "security=tls&insecure=0&allowInsecure=0", "security=tls&alpn=h3,h3", "security=tls&alpn=h2,",
    "security=tls&alpn=%E4%B8%AD", "security=tls&alpn=h%202", "security=tls&pbk=x", "flow=xtls-rprx-vision",
    "obfs=salamander", "packet_encoding=xudp&packetEncoding=xudp", "bt10=" + extra({server:"shadow.example"}),
    "bt10=" + extra({tls:{insecure:true}}), "bt10=" + extra({type:"trojan"}),
    "bt10=" + extra('{"network":"tcp","network":"udp"}'), "bt10=" + extra({transport:{ping_timeout:"1m"}}),
    "bt10=" + extra({detour:"out"}), "bt10=" + extra({__not_a_field:1}), "unexpected=1"
]) assert.throws(() => importNode(raw + bad), Error, bad);
for (const bad of [
    "8443?type=ws", "8443?obfs=gecko", "8443?obfs-password=missing", "8443?hop-interval=10",
    "8443?security=none", "8443?fp=chrome", "8443?mport=8000-8100,8100-8200",
    "8443?mport=53", "8443?mport=800-900", "8443?mport=17892", "8443?mport=900-899",
    "8443-8843?ports=8090-9000", "8443?insecure=true", "8443?bt10=" + extra({multiplex:{enabled:true}})
]) assert.throws(() => importNode(rawHy + bad), Error, bad);
for (const bad of [
    {certificate_path:"/tmp/cert"}, {insecure:true}, {client_key_path:"file"}, {insecure:"false"},
    {alpn:[...alpn,"one-more"]}, {alpn:["a".repeat(256)]}, {alpn:[""]}, {alpn:["h2,h3"]},
    {alpn:["\u007f"]}, {alpn:["h3","h3"]}, {alpn:[]}, {server_name:":::"},
    {min_version:"1.3", max_version:"1.2"}, {disabled:true}, {utls:{enabled:true,fingerprint:"bogus"}},
    {curve_preferences:Array.from({length:6}, (_, i) => "P" + i)}
]) assert.throws(() => json({...valid,tls:{enabled:true,...bad}}));
for (const bad of [
    {detour:"other"}, {uuid:"********"}, {network:["tcp","tcp"]}, {packet_encoding:"none"},
    {multiplex:{enabled:true, max_connections:8,max_streams:10}},
    {transport:{type:"httpupgrade",host:["x"]}}, {transport:{type:"ws",headers:{"X":"a","x":"b"}}},
    {transport:{type:"http",host:["a"],headers:{host:"b"}}}, {transport:{type:"http",headers:{Host:"x"}}}, {transport:{type:"quic","":1}},
    {transport:{type:"ws",headers:{"X":"********"}}}, {transport:{type:"http",headers:{"X":["foo\rbar"]}}},
    {transport:{type:"ws",headers:{"Cookie":"ok\r\nFake: bad"}}}
]) assert.throws(() => json({...valid,...bad}));
assert.throws(() => importNode(JSON.stringify(valid).replace('{"type":', '{"t\\u0079pe":"vless","type":')));
assert.throws(() => json({...reality,tls:{...reality.tls,disable_sni:true}}));
assert.throws(() => json({...gecko,stream_receive_window:"1 MiB"}));
assert.throws(() => json({...gecko,connection_receive_window:2147483648}));
assert.throws(() => json({...gecko,obfs:{...gecko.obfs,password:"********"}}));
assert.throws(() => json({...gecko,tls:{enabled:true,utls:{enabled:true,fingerprint:"chrome"}}}));
validateNode({...gecko, password:"********", obfs:{...gecko.obfs,password:"********"}}, true);
console.log("PASS duplicate options, incompatible transports, masked credentials and unsafe data rejected");
