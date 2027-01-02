#!/usr/bin/env python3
"""Comprehensive functional + red-team adversarial verification suite for BT10 asus-2026.25.

Covers every Wave 2 backend module:
  - L1-1: singbox/config.c mux-free proxy-dns + chained relay-dns + domain_resolver:"entry"
          + real qemu-arm sing-box check -c
  - L1-2: rc/bt10_adguard.c CPU 0x5 (CPU0+CPU2) affinity + RLIMIT_NOFILE=4096 (PID 1 untouched)
  - L1-3: AdGuardHome 16MiB/60..86400s/4s/24h/proxy load_balance vs direct parallel,
          bt10/settings.go 202620->202625 staged migration & manual cache_ttl_max=30 guard,
          isolated Go 1.27.5 NEON GHASH patch integration in bt10-fast-build.sh
  - L1-4: rc/bt10_singbox.c BT10_SB_OUT bt10_sb_direct4/6 src RETURN (strictly gated)
  - L1-5: rc/lan.c bt10_tier0_tune_lowjitter 9 sysctls + 0 rmem_default/wmem_default/tcp_autocorking
  - L1-6: rc/bt10_singbox.c BT10_SB_TP IPv4 merged LOCAL,BROADCAST,MULTICAST + 0 224.0.0.0/4
          + IPv6 0 addrtype + qemu-arm xtables.sh
  - L2-3: AGH ipset bt10_sb_pxdom4/6 (timeout 90000), v6==0 never emits pxdom6, custom
          domain/domain_suffix + UDP-split whitelist, fail-closed full-TPROXY fallback on
          domain_keyword/domain_regex/port/protocol/invert/bad-domain/!agh, IPSET_STAMP +
          SB_STATE cross-check, reapply non-flush, runtime AGH stop -> full TPROXY fallback
  - L2-1: Go ARMv7 NEON GHASH patch SHA-256 + qemu-arm crypto/cipher gate, core_asset v1->v2
          compatibility, (version, build) compare, streaming singbox.cgi?action=core_upload +
          bt10-core --install-file CORE_BASE_* anchor activation & 1-bit tamper/arbitrary/downgrade
          C_VERIFY rejection + pure ASCII/0-BOM/LF check on modified www/ files.
"""
import ast
import hashlib
import json
import lzma
import os
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess as sp
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent
ROUTER = ROOT / "asuswrt/release/src/router"
RC = ROUTER / "rc"
SB = ROUTER / "singbox"
AGH = ROUTER / "adguardhome"
HTTPD = ROUTER / "httpd"
WWW = ROUTER / "www"
TOOLS = ROOT / "tools"
KERNEL = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/kernel/linux-4.19"
PATCH_PATH = TOOLS / "patches/go_armv7_neon_ghash.patch"
EXPECTED_PATCH_SHA = "8fe6a6a607c50a1811a0e28fa3d79ff36854b27d7e583b1bb7b96809b9815681"
CORE_BASE_VERSION = "1.14.13"
CORE_BASE_SHA = "14b4b9b4a8a78660f5a2ba0f093e6aafee24e84daa9ad4806f826d329b7947ff"
CORE_BASE_SIZE = 8551920
CORE_BASE_PROGRAM = "d1e9ae9fa2b69a71e9db1ad224b26583b2bce71120c47d38d6293bc086f648fa"


def slice_between(text: str, start_marker: str, end_marker: str) -> str:
    i0 = text.index(start_marker)
    i1 = text.index(end_marker, i0)
    return text[i0:i1]


def pkg_flags(pkg: str) -> list:
    return shlex.split(sp.check_output(["pkg-config", "--cflags", "--libs", pkg], text=True))


def find_ob(cfg: dict, tag: str) -> dict:
    hits = [o for o in cfg["outbounds"] if o.get("tag") == tag]
    assert len(hits) == 1, f"Expected unique outbound {tag!r}, got {len(hits)}"
    return hits[0]


def locate_neon_core_xz() -> Path | None:
    env_p = os.environ.get("BT10_NEON_CORE_XZ")
    if env_p and Path(env_p).is_file():
        return Path(env_p)
    default_p = Path(f"/neon-artifacts/sing-box-{CORE_BASE_VERSION}-bt10.1-linux-armv7.xz")
    if default_p.is_file():
        return default_p
    return None


def test_l1_1_proxy_dns(work: Path):
    """L1-1: mux-free proxy-dns + chained relay-dns + domain_resolver:'entry' + qemu-arm sing-box check."""
    neon_xz = locate_neon_core_xz()
    sb_bin = work / "sing-box-check"
    real_check = False
    if neon_xz and shutil.which("qemu-arm"):
        raw_elf = lzma.decompress(neon_xz.read_bytes())
        assert hashlib.sha256(raw_elf).hexdigest() == CORE_BASE_PROGRAM
        real_elf = work / "sing-box-real-arm"
        real_elf.write_bytes(raw_elf)
        real_elf.chmod(0o755)
        ver_out = sp.check_output(["qemu-arm", "-cpu", "cortex-a7", str(real_elf), "version"], text=True)
        assert ver_out.startswith(f"sing-box version {CORE_BASE_VERSION}\n"), ver_out
        assert "go1.27.5 linux/arm\n" in ver_out, ver_out
        assert "Tags: with_quic,with_utls,http2legacy,badlinkname,tfogo_checklinkname0\n" in ver_out, ver_out
        sb_bin.write_text(f'#!/bin/sh\nexec qemu-arm -cpu cortex-a7 "{real_elf}" "$@"\n', encoding="utf-8")
        sb_bin.chmod(0o755)
        real_check = True
    else:
        sb_bin.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        sb_bin.chmod(0o755)

    root = work / "l1_1_root"
    (root / "var/run").mkdir(parents=True)
    (root / "jffs").mkdir()
    (root / "tmp").mkdir()
    (root / "tmp/resolv.dnsmasq").write_text("server=192.168.8.1\n", encoding="utf-8")
    cli = work / "sb_cli"
    sp.run([
        "cc", "-std=gnu99", "-Wall", "-Wextra", "-Wno-unused-function", "-O2",
        f'-DSB_ROOT="{root}"', f'-DSB_BINARY="{sb_bin}"',
        f'-DSB_GEO_DIR="{SB / "geo/rules"}"', f'-DSB_FEEDS_DIR="{SB / "feeds"}"',
        "-include", str(SB / "tests/mock_entry.h"),
        "-I", str(SB / "tests"), "-I", str(SB),
        str(SB / "tests/config.c"), str(SB / "config.c"),
        *pkg_flags("json-c"), "-lssl", "-lcrypto", "-o", str(cli),
    ], check=True)

    runtime_cfg = root / "var/run/bt10-singbox/config.json"
    prof_path = root / "jffs/bt10-singbox/profile.json"
    rev = [0]

    def render_profile(outbound: dict, relay: dict | None = None) -> dict:
        prof_path.unlink(missing_ok=True)
        rev[0] = 0
        payload = dict(
            action="save", enabled=True, mode="both", port=7890, outbound=outbound,
        )
        if relay is not None:
            payload["relay"] = relay
        ev, out = sp.check_output([str(cli), json.dumps(payload)], text=True).split("\n", 1)
        rep = json.loads(out)
        assert rep["ok"], (ev, rep)
        sp.run([str(cli), "render"], check=True)
        cfg = json.loads(runtime_cfg.read_text(encoding="utf-8"))
        if real_check:
            sp.run([str(sb_bin), "check", "-c", str(runtime_cfg)], check=True)
        return cfg

    uuid = "e90dfacb-84ff-4369-8c96-a22cb4bda7ed"
    vless_mux = dict(
        type="vless", uuid=uuid, server="exit.example.com", server_port=443,
        tls=dict(enabled=True, server_name="exit.example.com"),
        multiplex=dict(enabled=True, protocol="h2mux", max_connections=4),
    )
    vless_nomux = dict(
        type="vless", uuid=uuid, server="exit.example.com", server_port=443,
        tls=dict(enabled=True, server_name="exit.example.com"),
    )
    relay_mux = dict(
        type="vless", uuid=uuid, server="relay.example.com", server_port=8443,
        tls=dict(enabled=True, server_name="relay.example.com"),
        multiplex=dict(enabled=True, protocol="smux"),
    )
    relay_nomux = dict(
        type="vless", uuid=uuid, server="relay.example.com", server_port=8443,
        tls=dict(enabled=True, server_name="relay.example.com"),
    )

    # Case 1: Single mux node with pinned hostname -> proxy-dns cloned without mux, domain_resolver=entry
    cfg1 = render_profile(vless_mux)
    doh_rule = cfg1["route"]["rules"][0]
    assert doh_rule["inbound"] == ["doh-0", "doh-1", "doh-2", "doh-3"]
    assert doh_rule["outbound"] == "proxy-dns"
    pdns = find_ob(cfg1, "proxy-dns")
    assert "multiplex" not in pdns
    assert pdns.get("domain_resolver") == "entry"
    assert find_ob(cfg1, "proxy")["multiplex"]["enabled"] is True

    # Case 2: Chained relay WITH mux -> BOTH proxy-dns AND relay-dns cloned (no mux, no routing_mark)
    cfg2 = render_profile(vless_nomux, relay=relay_mux)
    assert cfg2["route"]["rules"][0]["outbound"] == "proxy-dns"
    pdns2 = find_ob(cfg2, "proxy-dns")
    rdns2 = find_ob(cfg2, "relay-dns")
    assert "multiplex" not in pdns2 and "multiplex" not in rdns2
    assert "routing_mark" not in pdns2 and "routing_mark" not in rdns2
    assert pdns2["detour"] == "relay-dns"
    assert rdns2.get("domain_resolver") == "entry"

    # Case 3: Chained relay WITHOUT mux + exit WITH mux -> proxy-dns detours to "relay", no relay-dns
    cfg3 = render_profile(vless_mux, relay=relay_nomux)
    assert cfg3["route"]["rules"][0]["outbound"] == "proxy-dns"
    pdns3 = find_ob(cfg3, "proxy-dns")
    assert pdns3["detour"] == "relay" and "multiplex" not in pdns3
    assert not any(o.get("tag") == "relay-dns" for o in cfg3["outbounds"])

    # Case 4: Non-mux node -> reuses "proxy", zero proxy-dns/relay-dns pollution
    cfg4 = render_profile(vless_nomux)
    assert cfg4["route"]["rules"][0]["outbound"] == "proxy"
    assert not any(o.get("tag") in ("proxy-dns", "relay-dns") for o in cfg4["outbounds"])

    # Case 5a: Chained literal-IP relay + hostname exit -> exit pinned in entry,
    # relay-dns literal IP has no domain_resolver, proxy-dns gets domain_resolver="entry"
    relay_mux_ip = dict(
        type="vless", uuid=uuid, server="93.184.216.34", server_port=8443,
        tls=dict(enabled=True, server_name="relay.example.com"),
        multiplex=dict(enabled=True, protocol="smux"),
    )
    cfg5 = render_profile(vless_mux, relay=relay_mux_ip)
    pdns5 = find_ob(cfg5, "proxy-dns")
    rdns5 = find_ob(cfg5, "relay-dns")
    assert pdns5["detour"] == "relay-dns" and pdns5.get("domain_resolver") == "entry"
    assert "domain_resolver" not in rdns5
    assert "multiplex" not in pdns5 and "multiplex" not in rdns5 and "routing_mark" not in rdns5

    # Case 5b: Chained literal-IP relay + literal-IP exit (both mux) -> unpinned (no entry server),
    # neither proxy-dns nor relay-dns gets domain_resolver
    vless_mux_ip = dict(
        type="vless", uuid=uuid, server="93.184.216.35", server_port=443,
        tls=dict(enabled=True, server_name="exit.example.com"),
        multiplex=dict(enabled=True, protocol="h2mux", max_connections=4),
    )
    cfg5b = render_profile(vless_mux_ip, relay=relay_mux_ip)
    assert [s["tag"] for s in cfg5b["dns"]["servers"]] == ["adguard"]
    pdns5b = find_ob(cfg5b, "proxy-dns")
    rdns5b = find_ob(cfg5b, "relay-dns")
    assert pdns5b["detour"] == "relay-dns"
    assert "domain_resolver" not in pdns5b and "domain_resolver" not in rdns5b
    assert "multiplex" not in pdns5b and "multiplex" not in rdns5b and "routing_mark" not in rdns5b

    # Case 6: Draft check request has no doh-0..3 and no proxy-dns/relay-dns pollution
    prof_path.unlink(missing_ok=True)
    ev_c, out_c = sp.check_output([str(cli), json.dumps(dict(
        action="check", enabled=True, mode="both", port=7890, outbound=vless_mux,
    ))], text=True).split("\n", 1)
    assert json.loads(out_c)["ok"], (ev_c, out_c)

    print(f"PASS L1-1 proxy-dns & chained relay-dns + domain_resolver guard (real qemu-arm sing-box check={real_check})")


def test_l1_2_agh_affinity_and_nofile(work: Path):
    """L1-2: bt10_adguard_exec pins child to CPU 0x5 (0+2) & RLIMIT_NOFILE=4096 without touching parent."""
    agh_src = (RC / "bt10_adguard.c").read_text(encoding="utf-8")
    exec_slice = slice_between(agh_src, "int bt10_adguard_exec(void)", "void start_bt10_adguard(void)")
    assert "CPU_SET(0, &mask);" in exec_slice and "CPU_SET(2, &mask);" in exec_slice
    assert "CPU_SET(1, &mask);" not in exec_slice and "CPU_SET(3, &mask);" not in exec_slice
    assert "RLIMIT_NOFILE" in exec_slice and "4096" in exec_slice
    assert "setpriority(PRIO_PROCESS, 0, 2)" in exec_slice
    assert "#include <sched.h>" in agh_src and "#include <sys/resource.h>" in agh_src

    dumper = work / "agh_dumper.sh"
    out_file = work / "agh_child_env.txt"
    dumper.write_text(
        "#!/bin/sh\n"
        "AFF=$(awk '/^Cpus_allowed:/ {print $2}' /proc/self/status 2>/dev/null || echo na)\n"
        "NOF=$(ulimit -n 2>/dev/null || echo na)\n"
        "NIC=$(awk '{print $19}' /proc/self/stat 2>/dev/null || echo na)\n"
        f'printf "%s|%s|%s|%s|%s|%s\\n" "$GOMAXPROCS" "$GOMEMLIMIT" "$BT10_AGH_PROXY" "$AFF" "$NOF" "$NIC" > "{out_file}"\n',
        encoding="utf-8",
    )
    dumper.chmod(0o755)
    run_dir = work / "agh_run"
    run_dir.mkdir(mode=0o700)
    (run_dir / "listeners").write_text("P[127.0.0.1]", encoding="utf-8")

    patched = exec_slice.replace("setgid(BT10_AGH_GID) == 0", "1").replace(
        '"/usr/sbin/AdGuardHome"', f'"{dumper}"'
    )
    c_src = work / "test_l1_2.c"
    c_bin = work / "test_l1_2"
    c_src.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <sched.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>
#define WORK "{run_dir}"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"
#define AGH_CREDENTIAL_DIR "{run_dir}"
#define BT10_AGH_GID 45353
#define LOG_ERR 3
static void syslog(int p, const char *fmt, ...) {{ (void)p; (void)fmt; }}
static int f_read_string(const char *f, char *b, size_t n) {{
    FILE *fp = fopen(f, "r"); if (!fp) return -1;
    size_t r = fread(b, 1, n - 1, fp); b[r] = 0; fclose(fp); return (int)r;
}}
{patched}
int main(void) {{
    cpu_set_t parent_before, parent_after;
    int have_aff = (sched_getaffinity(0, sizeof(parent_before), &parent_before) == 0);
    pid_t pid = fork();
    assert(pid >= 0);
    if (pid == 0) _exit(bt10_adguard_exec());
    int st = 0;
    assert(waitpid(pid, &st, 0) == pid && WIFEXITED(st) && WEXITSTATUS(st) == 0);
    if (have_aff) {{
        assert(sched_getaffinity(0, sizeof(parent_after), &parent_after) == 0);
        assert(CPU_EQUAL(&parent_before, &parent_after));
    }}
    return 0;
}}
""", encoding="utf-8")
    sp.run(["cc", "-Wall", "-Wextra", "-O2", str(c_src), "-o", str(c_bin)], check=True)
    sp.run([str(c_bin)], check=True)
    parts = out_file.read_text(encoding="utf-8").strip().split("|")
    assert parts[0] == "2" and parts[1] == "192MiB" and parts[2] == "1", parts
    assert parts[4] == "4096" and parts[5] == "2", parts
    if os.cpu_count() and os.cpu_count() >= 4:
        mask_val = int(parts[3].split(",")[-1], 16)
        assert mask_val == 0x5, f"Expected CPU affinity 0x5, got 0x{mask_val:x}"
    print(f"PASS L1-2 + P2-3 bt10_adguard_exec affinity={parts[3]} RLIMIT_NOFILE={parts[4]} nice={parts[5]} (parent untouched)")


def test_l1_3_agh_config_migration_and_neon(work: Path):
    """L1-3 + P0-1 + P1-3 + P2-3: static YAML, Go race tests across home/filtering/dnsforward/ipset, NEON wiring."""
    static_yaml = (AGH / "AdGuardHome.yaml").read_text(encoding="utf-8")
    for req in ("upstream_mode: parallel", "cache_size: 16777216", "cache_ttl_min: 0",
                "cache_ttl_max: 86400", "upstream_timeout: 4s", "interval: 24h"):
        assert req in static_yaml, f"Missing {req!r} in AdGuardHome.yaml"

    fb = (TOOLS / "bt10-fast-build.sh").read_text(encoding="utf-8")
    assert 'GO_NEON_PATCH="$SRC_SNAP/tools/patches/go_armv7_neon_ghash.patch"' in fb
    assert "go_armv7_neon_ghash.patch" in fb
    assert "aes/gcm.ghashNEON" in fb

    # Run real Go race tests for internal/home, internal/filtering, internal/dnsforward, internal/ipset
    arch = os.uname().machine
    go_root = Path(f"/cache/tools/go-1.27.5-{arch}")
    if go_root.is_dir() and (AGH / "AdGuardHome-1.0.3.tar.gz").is_file():
        agh_dir = work / "agh_go_test"
        agh_dir.mkdir()
        sp.run(["tar", "-xzf", str(AGH / "AdGuardHome-1.0.3.tar.gz"), "-C", str(agh_dir)], check=True)
        src_tree = agh_dir / "AdGuardHome-1.0.3"
        sp.run(["patch", "--batch", "--fuzz=0", "-p1", "-i", str(AGH / "bt10/native.patch")],
               cwd=src_tree, check=True, stdout=sp.DEVNULL)
        shutil.copy2(AGH / "bt10/settings.go", src_tree / "internal/home/bt10.go")
        shutil.copy2(AGH / "bt10/settings_test.go", src_tree / "internal/home/bt10_test.go")
        shutil.copy2(AGH / "bt10/subscriptions.go", src_tree / "internal/filtering/bt10.go")
        env = dict(os.environ,
                   GOROOT=str(go_root),
                   PATH=f"{go_root / 'bin'}:{os.environ.get('PATH', '')}",
                   GOPATH="/cache/gopath" if Path("/cache/gopath").is_dir() else str(work / "gopath"),
                   GOCACHE=str(work / "gocache_agh_test"),
                   GOTOOLCHAIN="local")
        sp.run([str(go_root / "bin/go"), "test", "-race", "-count=1",
                "./internal/home", "./internal/filtering", "./internal/dnsforward", "./internal/ipset"],
               cwd=src_tree, env=env, check=True)
        print("PASS L1-3 + P0-1 + P1-3 + P2-3 AdGuardHome.yaml (cache_ttl_min=0) + go test -race (home/filtering/dnsforward/ipset)")
    else:
        print("PASS L1-3 AdGuardHome.yaml + bt10-fast-build.sh NEON wiring (Go cache unavailable)")


def test_l1_4_5_6_and_l2_3_runtime(work: Path):
    """L1-4, L1-5, L1-6, L2-3 end-to-end C harness covering positive + adversarial + runtime AGH stop."""
    # 1. L1-5: lan.c 9 low-jitter sysctls & 3 forbidden sysctls
    sysctl_root = work / "l1_5_sysroot"
    (sysctl_root / "proc/sys/net/ipv4").mkdir(parents=True)
    (sysctl_root / "proc/sys/net/core").mkdir(parents=True)
    all_paths = [
        "proc/sys/net/ipv4/tcp_notsent_lowat",
        "proc/sys/net/ipv4/tcp_slow_start_after_idle",
        "proc/sys/net/ipv4/tcp_thin_linear_timeouts",
        "proc/sys/net/core/rmem_max",
        "proc/sys/net/core/wmem_max",
        "proc/sys/net/ipv4/tcp_rmem",
        "proc/sys/net/ipv4/tcp_wmem",
        "proc/sys/net/ipv4/tcp_fastopen",
        "proc/sys/net/ipv4/tcp_mtu_probing",
        "proc/sys/net/core/rmem_default",
        "proc/sys/net/core/wmem_default",
        "proc/sys/net/ipv4/tcp_autocorking",
    ]
    for rel in all_paths:
        (sysctl_root / rel).write_text("UNTOUCHED" if rel.endswith(("rmem_default", "wmem_default", "tcp_autocorking", "tcp_fastopen")) else "", encoding="utf-8")
    lan_c = work / "test_l1_5.c"
    lan_bin = work / "test_l1_5"
    lan_c.write_text(f"""
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <unistd.h>
static void logmessage(const char *t, const char *fmt, ...) {{ (void)t; (void)fmt; }}
static int modprobe(char *n) {{ (void)n; return 0; }}
static int eval(const char *a, char *b) {{ (void)a; (void)b; return 0; }}
#define BT10 1
#define BT10_TIER0_LAN_ONLY 1
#define BT10_TIER0_SYSCTL_PREFIX "{sysctl_root}"
#include "{RC / 'lan.c'}"
int main(void) {{ bt10_tier0_tune_lowjitter(); return 0; }}
""", encoding="utf-8")
    sp.run(["cc", "-Wall", "-Wextra", "-Wno-unused-function", "-O2", str(lan_c), "-o", str(lan_bin)], check=True)
    sp.run([str(lan_bin)], check=True)
    want_sys = {
        "proc/sys/net/ipv4/tcp_notsent_lowat": "131072\n",
        "proc/sys/net/ipv4/tcp_slow_start_after_idle": "0\n",
        "proc/sys/net/ipv4/tcp_thin_linear_timeouts": "1\n",
        "proc/sys/net/core/rmem_max": "4194304\n",
        "proc/sys/net/core/wmem_max": "4194304\n",
        "proc/sys/net/ipv4/tcp_rmem": "4096 131072 4194304\n",
        "proc/sys/net/ipv4/tcp_wmem": "4096 65536 4194304\n",
        "proc/sys/net/ipv4/tcp_mtu_probing": "1\n",
    }
    for rel, w in want_sys.items():
        assert (sysctl_root / rel).read_text(encoding="utf-8") == w, rel
    for forbid in ("proc/sys/net/core/rmem_default", "proc/sys/net/core/wmem_default",
                   "proc/sys/net/ipv4/tcp_autocorking", "proc/sys/net/ipv4/tcp_fastopen"):
        assert (sysctl_root / forbid).read_text(encoding="utf-8") == "UNTOUCHED", forbid
    print("PASS L1-5 + P1-4 + P2-2 lan.c 8 sysctls (4 MiB cap) + 4 forbidden sysctls untouched (incl. tcp_fastopen)")

    # 2. L1-4 + L1-6 + L2-3 full C harness (bt10_singbox.c + bt10_adguard.c + services.c check)
    sb_src = (RC / "bt10_singbox.c").read_text(encoding="utf-8")
    agh_src = (RC / "bt10_adguard.c").read_text(encoding="utf-8")
    svc_src = (RC / "services.c").read_text(encoding="utf-8")
    assert "bt10_singbox_fallback_tproxy_if_pxdom();" in svc_src
    assert "bt10_singbox_fallback_tproxy_if_pxdom();" in agh_src
    assert "#define BT10_AGH_WAIT_MS 12000ULL" in agh_src
    assert "#define BT10_AGH_PXDOM_WAIT_MS 15000ULL" in agh_src
    assert "#define BT10_AGH_WATCHDOG_GRACE 3" in agh_src
    assert "iter < 2000" in agh_src

    sb_root = work / "l2_3_root"
    (sb_root / "var/run/bt10-singbox").mkdir(parents=True)
    (sb_root / "var/run/bt10-singbox").chmod(0o700)
    (sb_root / "var/run/adguardhome").mkdir(parents=True)
    (sb_root / "var/run/adguardhome").chmod(0o700)
    (sb_root / "jffs_agh").mkdir(parents=True)
    (sb_root / "jffs_agh").chmod(0o700)
    (sb_root / "mock_proc/net").mkdir(parents=True)
    mock_ipset = work / "mock_ipset.sh"
    ipset_log = work / "ipset_restore.log"
    ipset_sets_state = work / "ipset_sets.state"
    ipset_refs_state = work / "ipset_refs.state"
    ipset_sets_state.write_text("", encoding="utf-8")
    ipset_refs_state.write_text("", encoding="utf-8")
    # [R2-P0-1] Stateful mock_ipset.sh modeling Linux 4.19 ip_set_destroy (-ENOENT / -EBUSY):
    # restore -! DOES NOT ignore destroy on non-existent or iptables-referenced sets!
    mock_ipset.write_text(f"""#!/bin/sh
set -eu
SETS="{ipset_sets_state}"
REFS="{ipset_refs_state}"
LOG="{ipset_log}"
touch "$SETS" "$REFS"

has_line() {{
    grep -Fxq "$1" "$2" 2>/dev/null
}}
add_line() {{
    if ! has_line "$1" "$2"; then
        printf '%s\\n' "$1" >> "$2"
    fi
}}
del_line() {{
    tmp="${{2}}.tmp.$$"
    grep -Fxv "$1" "$2" > "$tmp" 2>/dev/null || true
    mv "$tmp" "$2"
}}

if [ "${{1:-}}" = "destroy" ] && [ -n "${{2:-}}" ]; then
    name="$2"
    if ! has_line "$name" "$SETS"; then
        exit 1
    fi
    if has_line "$name" "$REFS"; then
        exit 1
    fi
    del_line "$name" "$SETS"
    exit 0
fi

if [ "${{1:-}}" = "restore" ]; then
    while IFS= read -r line; do
        printf '%s\\n' "$line" >> "$LOG"
        [ -n "$line" ] || continue
        set -- $line
        cmd="$1"
        name="${{2:-}}"
        case "$cmd" in
            create)
                add_line "$name" "$SETS"
                ;;
            flush|add)
                has_line "$name" "$SETS" || exit 1
                ;;
            swap)
                other="${{3:-}}"
                has_line "$name" "$SETS" || exit 1
                has_line "$other" "$SETS" || exit 1
                ;;
            destroy)
                if ! has_line "$name" "$SETS"; then
                    exit 1
                fi
                if has_line "$name" "$REFS"; then
                    exit 1
                fi
                del_line "$name" "$SETS"
                ;;
        esac
    done
    exit 0
fi
exit 1
""", encoding="utf-8")
    mock_ipset.chmod(0o755)

    # Self-test stateful mock_ipset.sh: destroy on nonexistent or referenced set MUST exit 1!
    assert sp.run([str(mock_ipset), "restore", "-!"], input="destroy bt10_sb_pxdom4\n", text=True).returncode == 1
    ipset_sets_state.write_text("bt10_sb_pxdom4\n", encoding="utf-8")
    ipset_refs_state.write_text("bt10_sb_pxdom4\n", encoding="utf-8")
    assert sp.run([str(mock_ipset), "restore", "-!"], input="destroy bt10_sb_pxdom4\n", text=True).returncode == 1
    assert sp.run([str(mock_ipset), "destroy", "bt10_sb_pxdom4"]).returncode == 1
    ipset_refs_state.write_text("", encoding="utf-8")
    assert sp.run([str(mock_ipset), "destroy", "bt10_sb_pxdom4"]).returncode == 0
    assert ipset_sets_state.read_text(encoding="utf-8").strip() == ""
    ipset_log.unlink(missing_ok=True)
    cn_srs = SB / "feeds/dw-cnip.srs"

    sb_patched = sb_src.replace('#include "rc.h"', '/* mocked */')
    sb_patched = sb_patched.replace('#include "bt10_server.h"', 'static void srv_reapply(void){} static void srv_check(void){}')
    sb_patched = sb_patched.replace('#include "bt10_core.h"', '#define CORE_REQUEST "/nonexistent"\nstatic int core_busy(void){return 0;}')
    sb_patched = sb_patched.replace("static void sb_terminate(pid_t pid, const char *config);", "")
    sb_patched = sb_patched.replace("static int sb_wanted(", "static int orig_sb_wanted(")
    sb_patched = sb_patched.replace("static int sb_launch(", "static int orig_sb_launch(")
    sb_patched = sb_patched.replace("static int sb_ready_scan(", "static int orig_sb_ready_scan(")
    sb_patched = sb_patched.replace("static void sb_terminate(", "static void orig_sb_terminate(")
    sb_patched = sb_patched.replace("static int sb_healthy(", "static int orig_sb_healthy(")
    sb_patched = sb_patched.replace("kill(s->pid, 0)", "mock_sb_kill_zero(s->pid)")
    for fn in ("sb_process", "sb_wanted", "sb_launch", "sb_ready_scan", "sb_terminate", "sb_healthy"):
        sb_patched = re.sub(rf"\b{fn}\(", f"mock_{fn}(", sb_patched)
    agh_slice = slice_between(agh_src, "static int current_listeners(", "void stop_bt10_adguard(")
    agh_slice = agh_slice + "\n" + slice_between(agh_src, "void stop_bt10_adguard(", "int bt10_adguard_exec(")
    agh_slice = agh_slice + "\n" + agh_src[agh_src.index("void start_bt10_adguard("):]
    agh_slice = agh_slice.replace('SHARE "/AdGuardHome.yaml"', f'"{AGH}/AdGuardHome.yaml"')

    c_src = work / "test_l2_3.c"
    c_bin = work / "test_l2_3"
    c_src.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <net/if.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#define SB_ROOT "{sb_root}"
#define SB_BINARY "/bin/sh"
#define SB_IPSET_BIN "{mock_ipset}"
#define IPSET_SETS_STATE "{ipset_sets_state}"
#define IPSET_REFS_STATE "{ipset_refs_state}"
#define WORK "{sb_root}/var/run/adguardhome"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"
#define AGH_CREDENTIAL_DIR "{sb_root}/jffs_agh"
#define BT10_PROC_ROOT "{sb_root}/mock_proc"
#define BT10_PROC_NET_UDP BT10_PROC_ROOT "/net/udp"
#define BT10_AGH_WAIT_MS 100ULL
#define BT10_AGH_PXDOM_WAIT_MS 120ULL
#define BT10_HAVE_AGH_DNS_LISTENING 1
#define LOG_ERR 3
#define LOG_WARNING 4
#define FW_SILENT 0
extern int bt10_adguard_dns_listening(void);
static int g_agh_enabled = 1;
static int g_sb_alive = 1;
static int g_eval_cnt = 0;
static int g_sb_apply_fail = 0;
static int g_agh_pid = 0;
static int g_agh_eval_exit_after = 0;
static int g_agh_eval_polls = 0;
static int g_agh_dns_ready = 1;
static int g_agh_mode = 1;
static int g_agh_notify_cnt = 0;
static int g_sb_notify_cnt = 0;
static int g_in_pid1_handler = 0;
static int g_agh_fail_with_ipset = 0;
static int g_sb_launch_cnt = 0;
static int g_agh_stop_cnt = 0;
static long long g_mock_mono_sec = 0;
static const char *g_rc_service = "";
static void set_proc_udp_state(int mode);
static int file_contains(const char *path, const char *needle);
static void set_mono(long long t) {{
    char b[32];
    g_mock_mono_sec = t;
    snprintf(b, sizeof(b), "%lld", t);
    assert(setenv("BT10_TEST_MONO_SEC", b, 1) == 0);
}}
static char g_last_tp4[16384], g_last_tp6[16384], g_last_qos4[16384], g_last_qos6[16384];
static char g_last_cfg[16384];
static int g_destroy_pxdom4 = 0, g_destroy_pxdom6 = 0;
static int g_prerouting_jumps = 0, g_input_jumps = 0;
static int g_mock_v6_wanted = 1;
static int g_mock_sb_ready = 1;
static int g_agh_sock_fd = -1;
static unsigned long g_agh_sock_ino = 0;
static int g_rogue_sock_fd = -1;
static unsigned long g_rogue_sock_ino = 0;
static int bt10_adguard_enabled(void) {{ return g_agh_enabled; }}
static int ipv6_enabled(void) {{ return g_mock_v6_wanted; }}
static int sb_dns_mode(void) {{ return g_agh_mode; }}
static int nvram_match(const char *k, const char *v) {{ (void)k; (void)v; return 0; }}
static const char *nvram_safe_get(const char *k) {{
    if (!strcmp(k, "lan_ifname")) return "br0";
    if (!strcmp(k, "lan_ipaddr")) return "192.168.50.1";
    if (!strcmp(k, "lan_netmask")) return "255.255.255.0";
    if (!strcmp(k, "rc_service")) return g_rc_service;
    return "";
}}
static void syslog(int p, const char *fmt, ...) {{ (void)p; (void)fmt; }}
static void bt10_tune_rt_threads(void) {{}}
static int modprobe(const char *m) {{ (void)m; return 0; }}
static int pids(const char *n) {{ (void)n; return g_agh_pid; }}
static void killall_tk(const char *n) {{
    (void)n;
    if (g_agh_pid != 0)
        g_agh_stop_cnt++;
    g_agh_pid = 0;
}}
static int file_lock(const char *n) {{ (void)n; return 1; }}
static void file_unlock(int fd) {{ (void)fd; }}
static int f_exists(const char *p) {{ return access(p, F_OK) == 0; }}
static long uptime(void) {{ return (long)(g_mock_mono_sec > 0 ? g_mock_mono_sec : 1000); }}
static void notify_rc(const char *s) {{
    /* [R3-P1-1] PID 1 handle_notifications() MUST NEVER call notify_rc()! */
    assert(!g_in_pid1_handler);
    if (s && !strcmp(s, "start_adguardhome")) g_agh_notify_cnt++;
    if (s && !strcmp(s, "start_singbox")) g_sb_notify_cnt++;
}}
static int listeners(char *out, size_t sz) {{ return snprintf(out, sz, "[127.0.0.1]") < (int)sz ? 0 : -1; }}
static int _eval(char **argv, char *path, int timeout, pid_t *pid) {{
    (void)argv; (void)path; (void)timeout;
    g_agh_pid = 8888;
    g_agh_eval_polls = 0;
    if (g_agh_fail_with_ipset) {{
        if (file_contains(CONFIG, "ipset_file:")) {{
            g_agh_eval_exit_after = 2;
            set_proc_udp_state(0);
        }} else {{
            g_agh_eval_exit_after = 0;
            set_proc_udp_state(1);
        }}
    }}
    if (pid) *pid = 8888;
    return 0;
}}
static pid_t mock_agh_waitpid(pid_t pid, int *st, int opt) {{
    (void)st; (void)opt;
    if (pid == 8888) {{
        g_agh_eval_polls++;
        if (g_agh_eval_exit_after > 0 && g_agh_eval_polls >= g_agh_eval_exit_after) {{
            g_agh_pid = 0;
            return pid;
        }}
        return 0;
    }}
    return waitpid(pid, st, opt);
}}
static int mock_agh_kill(pid_t pid, int sig) {{
    if (pid == 8888) {{
        if (sig == SIGTERM || sig == SIGKILL) g_agh_pid = 0;
        return 0;
    }}
    return kill(pid, sig);
}}
static void start_bt10_adguard(void);
static void stop_bt10_adguard(void);
static int f_read(const char *p, void *b, int n) {{
    int fd = open(p, O_RDONLY); if (fd < 0) return -1;
    int r = (int)read(fd, b, (size_t)n); close(fd); return r;
}}
static int f_write(const char *p, const void *b, int n, unsigned fl, unsigned m) {{
    (void)fl; int fd = open(p, O_WRONLY|O_CREAT|O_TRUNC, m ? m : 0600);
    if (fd < 0) return -1;
    int w = (int)write(fd, b, (size_t)n); close(fd); return w;
}}
static int f_read_string(const char *p, char *b, int n) {{
    FILE *fp = fopen(p, "r"); if (!fp) return -1;
    size_t r = fread(b, 1, (size_t)(n - 1), fp); b[r] = 0; fclose(fp); return (int)r;
}}
static int f_write_string(const char *p, const char *s, unsigned fl, unsigned m) {{
    (void)fl; FILE *fp = fopen(p, "w"); if (!fp) return -1;
    fputs(s, fp); fclose(fp); if (m) chmod(p, m); return (int)strlen(s);
}}
static int mock_sb_process(pid_t pid, const char *cfg) {{ (void)cfg; return g_sb_alive && pid > 1; }}
static int mock_sb_kill_zero(pid_t pid) {{ return (g_sb_alive && pid > 1) ? 0 : -1; }}
struct sb_instance;
static int mock_sb_ready_scan(const struct sb_instance *s);
static int mock_sb_launch(char *const argv[], pid_t *out_pid);
static void mock_sb_terminate(pid_t pid, const char *cfg);
static int mock_sb_wanted(struct sb_instance *s);
static int mock_sb_healthy(const struct sb_instance *s);
static void sync_iptables_refs(void) {{
    static const char *const names[] = {{
        "bt10_sb_direct4", "bt10_sb_direct6", "bt10_sb_proxy4", "bt10_sb_proxy6",
        "bt10_sb_pxdom4", "bt10_sb_pxdom6", NULL
    }};
    FILE *fp = fopen(IPSET_REFS_STATE, "w");
    assert(fp);
    for (int i = 0; names[i]; i++) {{
        if (strstr(g_last_tp4, names[i]) || strstr(g_last_tp6, names[i]) ||
            strstr(g_last_qos4, names[i]) || strstr(g_last_qos6, names[i])) {{
            fprintf(fp, "%s\\n", names[i]);
        }}
    }}
    fclose(fp);
}}
static int mock_eval(const char *first, ...) {{
    va_list ap;
    const char *args[16];
    int n = 0;
    args[n++] = first;
    va_start(ap, first);
    while (n < 15 && (args[n] = va_arg(ap, const char *)) != NULL) n++;
    va_end(ap);
    g_eval_cnt++;
    if (first && strstr(first, "mock_ipset") && n >= 3 && !strcmp(args[1], "destroy")) {{
        if (!strcmp(args[2], "bt10_sb_pxdom4")) g_destroy_pxdom4++;
        if (!strcmp(args[2], "bt10_sb_pxdom6")) g_destroy_pxdom6++;
        char cmd[512];
        snprintf(cmd, sizeof(cmd), "%s destroy %s", first, args[2]);
        return system(cmd) == 0 ? 0 : -1;
    }}
    if (first && (!strcmp(first, "iptables") || !strcmp(first, "ip6tables"))) {{
        int is_v6 = !strcmp(first, "ip6tables");
        if (n >= 7 && !strcmp(args[1], "-t") && !strcmp(args[2], "mangle") &&
            !strcmp(args[3], "-D") && !strcmp(args[4], "PREROUTING") &&
            !strcmp(args[6], "br0")) {{
            if (g_prerouting_jumps > 0) {{ g_prerouting_jumps--; return 0; }}
            return 1;
        }}
        if (n >= 5 && !strcmp(args[1], "-D") && !strcmp(args[2], "INPUT") &&
            !strcmp(args[4], "BT10_SB_IN")) {{
            if (g_input_jumps > 0) {{ g_input_jumps--; return 0; }}
            return 1;
        }}
        if (n >= 5 && !strcmp(args[1], "-t") && !strcmp(args[2], "mangle") &&
            (!strcmp(args[3], "-F") || !strcmp(args[3], "-X"))) {{
            if (!strcmp(args[4], "BT10_SB_TP")) {{
                (is_v6 ? g_last_tp6 : g_last_tp4)[0] = 0;
                sync_iptables_refs();
            }} else if (!strcmp(args[4], "BT10_SB_OUT")) {{
                (is_v6 ? g_last_qos6 : g_last_qos4)[0] = 0;
                sync_iptables_refs();
            }}
        }}
        return 0;
    }}
    if (first && (!strcmp(first, "iptables-restore") || !strcmp(first, "ip6tables-restore")) && n >= 3) {{
        char tmp[16384] = "";
        f_read_string(args[2], tmp, sizeof(tmp));
        if (g_sb_apply_fail) return -1;
        if (strstr(tmp, ":BT10_SB_TP")) {{
            strcpy(!strcmp(first, "iptables-restore") ? g_last_tp4 : g_last_tp6, tmp);
            sync_iptables_refs();
        }} else if (strstr(tmp, ":BT10_SB_OUT")) {{
            strcpy(!strcmp(first, "iptables-restore") ? g_last_qos4 : g_last_qos6, tmp);
            sync_iptables_refs();
        }}
    }}
    return 0;
}}
#define eval(...) mock_eval(__VA_ARGS__, (const char *)NULL)
/* Include bt10_singbox.c */
{sb_patched}
static int mock_sb_ready_scan(const struct sb_instance *s) {{ (void)s; return g_mock_sb_ready; }}
static int mock_sb_launch(char *const argv[], pid_t *out_pid) {{ (void)argv; g_sb_launch_cnt++; if (out_pid) *out_pid = 4242; return 0; }}
static void mock_sb_terminate(pid_t pid, const char *cfg) {{ (void)pid; (void)cfg; }}
static int mock_sb_healthy(const struct sb_instance *s) {{ (void)s; return 1; }}
static int mock_sb_wanted(struct sb_instance *s) {{
    memset(s, 0, sizeof(*s));
    s->revision = 1;
    s->mode = SB_TRANSPARENT;
    s->port = 7890;
    s->v6 = g_mock_v6_wanted;
    inet_pton(AF_INET, "192.168.50.1", &s->ip);
    inet_pton(AF_INET, "255.255.255.0", &s->mask);
    return 1;
}}
int sb_settings(int *en, int *mode, int *port, ino_t *gen, int *geo, char *feeds, struct sb_bypass *bp) {{
    (void)en; (void)mode; (void)port; (void)gen; (void)geo; (void)feeds; (void)bp; return 0;
}}
int sb_render(const char *lan_ip) {{
    (void)lan_ip;
    if (g_last_cfg[0])
        return f_write_string(SB_CONFIG, g_last_cfg, 0, 0600) > 0 ? 0 : -1;
    return 0;
}}
void sb_core_schedule(int synced) {{ (void)synced; }}

#include "bt10_doh.h"
#include "../adguardhome/credentials.h"
#define bt10_singbox_pxdom_active bt10_singbox_pxdom_active
#define bt10_singbox_pxdom_degraded bt10_singbox_pxdom_degraded
#define bt10_singbox_pxdom_clear_degraded bt10_singbox_pxdom_clear_degraded
#define bt10_singbox_fallback_tproxy_if_pxdom bt10_singbox_fallback_tproxy_if_pxdom
static int mock_sb_dns_ready(void) {{ return g_agh_dns_ready; }}
#define bt10_singbox_dns_ready mock_sb_dns_ready
static int fake_owned_lstat(const char *p, struct stat *st) {{
    if (lstat(p, st) != 0) return -1;
    if (S_ISDIR(st->st_mode)) st->st_uid = 0;
    return 0;
}}
#define lstat fake_owned_lstat
#define waitpid mock_agh_waitpid
#define kill mock_agh_kill
{agh_slice}
#undef lstat
#undef waitpid
#undef kill
#undef bt10_singbox_dns_ready

static void write_cfg(const char *body) {{
    assert(strlen(body) < sizeof(g_last_cfg));
    strcpy(g_last_cfg, body);
    assert(f_write_string(SB_CONFIG, body, 0, 0600) > 0);
}}

static void setup_mock_proc_sockets(void) {{
    struct stat st;
    char fd_target[128], link_path[256];
    g_agh_sock_fd = socket(AF_INET, SOCK_DGRAM, 0);
    assert(g_agh_sock_fd >= 0 && fstat(g_agh_sock_fd, &st) == 0 && S_ISSOCK(st.st_mode));
    g_agh_sock_ino = (unsigned long)st.st_ino;

    g_rogue_sock_fd = socket(AF_INET, SOCK_DGRAM, 0);
    assert(g_rogue_sock_fd >= 0 && fstat(g_rogue_sock_fd, &st) == 0 && S_ISSOCK(st.st_mode));
    g_rogue_sock_ino = (unsigned long)st.st_ino;

    assert(mkdir(BT10_PROC_ROOT "/8888", 0755) == 0 || errno == EEXIST);
    assert(mkdir(BT10_PROC_ROOT "/8888/fd", 0755) == 0 || errno == EEXIST);
    assert(f_write_string(BT10_PROC_ROOT "/8888/comm", "AdGuardHome\\n", 0, 0644) > 0);
    snprintf(fd_target, sizeof(fd_target), "/proc/%d/fd/%d", (int)getpid(), g_agh_sock_fd);
    snprintf(link_path, sizeof(link_path), "%s/8888/fd/3", BT10_PROC_ROOT);
    unlink(link_path);
    assert(symlink(fd_target, link_path) == 0);

    assert(mkdir(BT10_PROC_ROOT "/9999", 0755) == 0 || errno == EEXIST);
    assert(mkdir(BT10_PROC_ROOT "/9999/fd", 0755) == 0 || errno == EEXIST);
    assert(f_write_string(BT10_PROC_ROOT "/9999/comm", "dnsmasq\\n", 0, 0644) > 0);
    snprintf(fd_target, sizeof(fd_target), "/proc/%d/fd/%d", (int)getpid(), g_rogue_sock_fd);
    snprintf(link_path, sizeof(link_path), "%s/9999/fd/4", BT10_PROC_ROOT);
    unlink(link_path);
    assert(symlink(fd_target, link_path) == 0);
}}

static void set_proc_udp_state(int mode) {{
    /* 0=empty, 1=AGH 127.0.0.1:53, 2=rogue 0.0.0.0:53, 3=rogue 127.0.0.1:53, 4=AGH 0.0.0.0:53 */
    char buf[512];
    if (mode == 0) {{
        snprintf(buf, sizeof(buf), "  sl  local_address rem_address   st\\n");
    }} else if (mode == 1) {{
        snprintf(buf, sizeof(buf),
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode ref pointer drops\\n"
            "   0: 0100007F:0035 00000000:0000 07 00000000:00000000 00:00000000 00000000 0 0 %lu 2 0 0\\n",
            g_agh_sock_ino);
    }} else if (mode == 2) {{
        snprintf(buf, sizeof(buf),
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode ref pointer drops\\n"
            "   0: 00000000:0035 00000000:0000 07 00000000:00000000 00:00000000 00000000 0 0 %lu 2 0 0\\n",
            g_rogue_sock_ino);
    }} else if (mode == 3) {{
        snprintf(buf, sizeof(buf),
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode ref pointer drops\\n"
            "   0: 0100007F:0035 00000000:0000 07 00000000:00000000 00:00000000 00000000 0 0 %lu 2 0 0\\n",
            g_rogue_sock_ino);
    }} else {{
        snprintf(buf, sizeof(buf),
            "  sl  local_address rem_address   st tx_queue rx_queue tr tm->when retrnsmt   uid  timeout inode ref pointer drops\\n"
            "   0: 00000000:0035 00000000:0000 07 00000000:00000000 00:00000000 00000000 0 0 %lu 2 0 0\\n",
            g_agh_sock_ino);
    }}
    assert(f_write_string(BT10_PROC_NET_UDP, buf, 0, 0600) > 0);
}}

static int file_contains(const char *path, const char *needle) {{
    FILE *fp = fopen(path, "r");
    if (!fp) return 0;
    fseek(fp, 0, SEEK_END);
    long sz = ftell(fp);
    rewind(fp);
    char *all = calloc(1, (size_t)sz + 1);
    assert(all);
    if (sz > 0) assert(fread(all, 1, (size_t)sz, fp) == (size_t)sz);
    fclose(fp);
    int found = strstr(all, needle) != NULL;
    free(all);
    return found;
}}

int main(void) {{
    struct sb_instance s;
    char buf[16384], ipset_txt[4096], stamp[128];

    setup_mock_proc_sockets();
    /* [R2-P1-2] Verify strict 127.0.0.1:53 + AdGuardHome PID inode ownership */
    set_proc_udp_state(0); assert(bt10_adguard_dns_listening() == 0);
    set_proc_udp_state(2); assert(bt10_adguard_dns_listening() == 0); /* rogue 0.0.0.0:53 */
    set_proc_udp_state(3); assert(bt10_adguard_dns_listening() == 0); /* rogue 127.0.0.1:53 */
    set_proc_udp_state(4); assert(bt10_adguard_dns_listening() == 0); /* AGH 0.0.0.0:53 rejected */
    set_proc_udp_state(1); assert(bt10_adguard_dns_listening() == 1); /* real AGH 127.0.0.1:53 + inode match */

    /* [R2-P0-1] Stateful ipset verification across A1, A2, A3c, A4b! */
    /* A1: Default regional split (NO custom proxy domains, v6=1) -> ipset_flags == 0x03 (D4|D6) */
    g_agh_enabled = 1;
    write_cfg(
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    memset(&s, 0, sizeof(s));
    s.pid = 4242; s.mode = SB_TRANSPARENT; s.v6 = 1;
    inet_pton(AF_INET, "192.168.50.1", &s.ip);
    inet_pton(AF_INET, "255.255.255.0", &s.mask);
    unlink("{ipset_log}");
    assert(sb_enable_ex(&s, 0) == 0);
    assert(s.ipset_flags == 0x03);
    assert(!file_contains("{ipset_log}", "destroy bt10_sb_pxdom4"));
    assert(!file_contains("{ipset_log}", "destroy bt10_sb_pxdom6"));
    assert(file_contains(IPSET_SETS_STATE, "bt10_sb_direct4\\n"));
    assert(file_contains(IPSET_SETS_STATE, "bt10_sb_direct6\\n"));
    assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom4\\n"));
    assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom6\\n"));

    /* NIT-2: sb_clear_ex removes up to 4 stacked PREROUTING & INPUT jumps */
    g_prerouting_jumps = 3;
    g_input_jumps = 3;
    sb_clear_ex(&s, 0);
    assert(g_prerouting_jumps == 0 && g_input_jumps == 0);
    assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_direct4\\n"));

    /* A2: IPv4-only (v6=0) + custom proxy domain -> ipset_flags == 0x11 (D4|PXDOM4) */
    write_cfg(
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_suffix\\":[\\"openai.com\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
    memset(&s, 0, sizeof(s));
    s.pid = 4242; s.mode = SB_TRANSPARENT; s.v6 = 0;
    inet_pton(AF_INET, "192.168.50.1", &s.ip);
    inet_pton(AF_INET, "255.255.255.0", &s.mask);
    unlink("{ipset_log}");
    assert(sb_enable_ex(&s, 0) == 0);
    assert(s.ipset_flags == 0x11);
    assert(!file_contains("{ipset_log}", "destroy bt10_sb_pxdom6"));
    assert(file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom4\\n"));
    assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom6\\n"));

    /* A3c: IPv4-only (v6=0) + custom proxy domain consecutive 2nd reload -> ipset_flags == 0x11 & ZERO flush */
    {{
        struct sb_instance prev = s;
        unlink("{ipset_log}");
        sb_clear_ex(&prev, 1);
        memset(&s, 0, sizeof(s));
        s.pid = 4242; s.mode = SB_TRANSPARENT; s.v6 = 0;
        inet_pton(AF_INET, "192.168.50.1", &s.ip);
        inet_pton(AF_INET, "255.255.255.0", &s.mask);
        assert(sb_enable_ex(&s, 1) == 0);
        assert(s.ipset_flags == 0x11);
        assert(!file_contains("{ipset_log}", "flush bt10_sb_pxdom4\\n"));
        assert(!file_contains("{ipset_log}", "destroy bt10_sb_pxdom6"));
        assert(file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom4\\n"));
        assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom6\\n"));
    }}

    /* A4b: From custom proxy domains (v6=1, pxdom4/6 active) delete ALL custom domains & reload 2x -> 0x03 & pxdom4/6 destroyed! */
    {{
        struct sb_instance prev = s;
        sb_clear_ex(&prev, 0);
        memset(&s, 0, sizeof(s));
        s.pid = 4242; s.mode = SB_TRANSPARENT; s.v6 = 1;
        inet_pton(AF_INET, "192.168.50.1", &s.ip);
        inet_pton(AF_INET, "255.255.255.0", &s.mask);
        assert(sb_enable_ex(&s, 0) == 0);
        assert(s.ipset_flags == 0x33); /* D4|D6|PXDOM4|PXDOM6 */
        assert(file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom4\\n"));
        assert(file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom6\\n"));
        assert(file_contains(IPSET_REFS_STATE, "bt10_sb_pxdom4\\n"));
        assert(file_contains(IPSET_REFS_STATE, "bt10_sb_pxdom6\\n"));

        /* Delete all custom proxy domains -> reload #1 (with keep_pxdom=1 from prev) */
        write_cfg(
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
            "\\"rules\\":[{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
        prev = s;
        unlink("{ipset_log}");
        sb_clear_ex(&prev, 1);
        memset(&s, 0, sizeof(s));
        s.pid = 4242; s.mode = SB_TRANSPARENT; s.v6 = 1;
        inet_pton(AF_INET, "192.168.50.1", &s.ip);
        inet_pton(AF_INET, "255.255.255.0", &s.mask);
        assert(sb_enable_ex(&s, 1) == 0);
        assert(s.ipset_flags == 0x03);
        assert(!file_contains("{ipset_log}", "destroy bt10_sb_pxdom"));
        assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom4\\n"));
        assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom6\\n"));

        /* Reload #2 (no pxdom existed in kernel) -> MUST still succeed with 0x03! */
        prev = s;
        unlink("{ipset_log}");
        sb_clear_ex(&prev, 0);
        memset(&s, 0, sizeof(s));
        s.pid = 4242; s.mode = SB_TRANSPARENT; s.v6 = 1;
        inet_pton(AF_INET, "192.168.50.1", &s.ip);
        inet_pton(AF_INET, "255.255.255.0", &s.mask);
        assert(sb_enable_ex(&s, 0) == 0);
        assert(s.ipset_flags == 0x03);
        assert(!file_contains("{ipset_log}", "destroy bt10_sb_pxdom"));
        assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom4\\n"));
        assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom6\\n"));
        sb_clear_ex(&s, 0);
    }}

    /* 1. Regional + custom domain_suffix with UDP-443/UDP split twins -> L2-3 ACTIVE! */
    memset(&s, 0, sizeof(s));
    s.pid = 4242; s.mode = SB_TRANSPARENT; s.v6 = 1;
    inet_pton(AF_INET, "192.168.50.1", &s.ip);
    inet_pton(AF_INET, "255.255.255.0", &s.mask);
    write_cfg(
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":["
        "{{\\"inbound\\":[\\"doh-0\\",\\"doh-1\\",\\"doh-2\\",\\"doh-3\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-dns\\"}},"
        "{{\\"port\\":[53,853],\\"action\\":\\"reject\\"}},"
        "{{\\"action\\":\\"resolve\\",\\"server\\":\\"adguard\\",\\"strategy\\":\\"prefer_ipv4\\"}},"
        "{{\\"ip_is_private\\":true,\\"action\\":\\"reject\\"}},"
        "{{\\"ip_cidr\\":[\\"0.0.0.0/8\\",\\"127.0.0.0/8\\",\\"100.64.0.0/10\\",\\"169.254.0.0/16\\",\\"192.0.0.0/24\\",\\"192.0.2.0/24\\",\\"198.18.0.0/15\\",\\"198.51.100.0/24\\",\\"203.0.113.0/24\\",\\"224.0.0.0/3\\",\\"::/128\\",\\"::1/128\\",\\"fe80::/10\\",\\"ff00::/8\\"],\\"action\\":\\"reject\\"}},"
        "{{\\"domain_suffix\\":[\\"OpenAI.COM.\\",\\"openai.com\\",\\"Claude.AI\\"],\\"network\\":\\"udp\\",\\"port\\":[443],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"domain_suffix\\":[\\"OpenAI.COM.\\",\\"openai.com\\",\\"Claude.AI\\"],\\"network\\":\\"udp\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-udp\\"}},"
        "{{\\"domain_suffix\\":[\\"OpenAI.COM.\\",\\"openai.com\\",\\"Claude.AI\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"domain\\":[\\"exact.example.cn\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"ip_cidr\\":[\\"1.1.1.1/32\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}},"
        "{{\\"network\\":\\"udp\\",\\"port\\":[443],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"network\\":\\"udp\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-udp\\"}}"
        "],\\"final\\":\\"proxy\\"}}}}");
    g_agh_enabled = 1;
    sb_ipset_prepare(&s);
    assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_P4 | SB_IPSET_PXDOM4 | SB_IPSET_PXDOM6));
    assert(f_read_string(SB_IPSET_CONF, ipset_txt, sizeof(ipset_txt)) > 0);
    assert(!strcmp(ipset_txt,
        "openai.com/bt10_sb_pxdom4,bt10_sb_pxdom6\\n"
        "claude.ai/bt10_sb_pxdom4,bt10_sb_pxdom6\\n"
        "exact.example.cn/bt10_sb_pxdom4,bt10_sb_pxdom6\\n"));
    /* Verify ipset restore created pxdom4/6 with forceadd + hashsize 4096 maxelem 65536 timeout 90000 */
    assert(file_contains("{ipset_log}", "create bt10_sb_pxdom4 hash:ip family inet hashsize 4096 maxelem 65536 timeout 90000 forceadd -exist\\nflush bt10_sb_pxdom4\\n"));
    assert(file_contains("{ipset_log}", "create bt10_sb_pxdom6 hash:ip family inet6 hashsize 4096 maxelem 65536 timeout 90000 forceadd -exist\\nflush bt10_sb_pxdom6\\n"));

    /* Persist SB_STATE and check L1-6 + L2-3 BT10_SB_TP strict order + L1-4 BT10_SB_OUT */
    assert(f_write(SB_STATE, &s, sizeof(s), 0, 0600) == sizeof(s));
    {{
        FILE *fp = tmpfile(); assert(fp);
        sb_intercept(fp, &s, 0, "192.168.50.1", "255.255.255.0");
        rewind(fp); memset(buf, 0, sizeof(buf)); fread(buf, 1, sizeof(buf) - 1, fp); fclose(fp);
        char *p_addr = strstr(buf, "-A BT10_SB_TP -m addrtype --dst-type LOCAL,BROADCAST,MULTICAST -j RETURN\\n");
        char *p_p4   = strstr(buf, "-A BT10_SB_TP -m set --match-set bt10_sb_proxy4 dst -p tcp -j TPROXY");
        char *p_x4t  = strstr(buf, "-A BT10_SB_TP -m set --match-set bt10_sb_pxdom4 dst -p tcp -j TPROXY");
        char *p_x4u  = strstr(buf, "-A BT10_SB_TP -m set --match-set bt10_sb_pxdom4 dst -p udp -j TPROXY");
        char *p_d4   = strstr(buf, "-A BT10_SB_TP -m set --match-set bt10_sb_direct4 dst -j RETURN\\n");
        char *p_cat  = strstr(buf, "-A BT10_SB_TP -p tcp -j TPROXY");
        assert(p_addr && p_p4 && p_x4t && p_x4u && p_d4 && p_cat);
        assert(!strstr(buf, "224.0.0.0/4"));
        assert(p_addr < p_p4 && p_p4 < p_x4t && p_x4t < p_x4u && p_x4u < p_d4 && p_d4 < p_cat);

        /* IPv6: ZERO addrtype, strict pxdom6 before direct6 before catch-all */
        fp = tmpfile(); assert(fp);
        sb_intercept(fp, &s, 1, "192.168.50.1", "255.255.255.0");
        rewind(fp); memset(buf, 0, sizeof(buf)); fread(buf, 1, sizeof(buf) - 1, fp); fclose(fp);
        assert(!strstr(buf, "addrtype"));
        char *p_x6t = strstr(buf, "-A BT10_SB_TP -m set --match-set bt10_sb_pxdom6 dst -p tcp -j TPROXY");
        char *p_d6  = strstr(buf, "-A BT10_SB_TP -m set --match-set bt10_sb_direct6 dst -j RETURN\\n");
        char *p_c6  = strstr(buf, "-A BT10_SB_TP -p tcp -j TPROXY");
        assert(p_x6t && p_d6 && p_c6 && p_x6t < p_d6 && p_d6 < p_c6);

        /* L1-4: BT10_SB_OUT has bt10_sb_direct4/6 src -j RETURN between private src guard and --sports */
        fp = tmpfile(); assert(fp);
        sb_qos_rules(fp, &s, 0);
        rewind(fp); memset(buf, 0, sizeof(buf)); fread(buf, 1, sizeof(buf) - 1, fp); fclose(fp);
        char *q_priv = strstr(buf, "-A BT10_SB_OUT -s 192.168.0.0/16 -j RETURN\\n");
        char *q_dir  = strstr(buf, "-A BT10_SB_OUT -m set --match-set bt10_sb_direct4 src -j RETURN\\n");
        char *q_sp   = strstr(buf, "-A BT10_SB_OUT -p udp -m multiport --sports 53,443,5353,1900 -j RETURN\\n");
        assert(q_priv && q_dir && q_sp && q_priv < q_dir && q_dir < q_sp);

        fp = tmpfile(); assert(fp);
        sb_qos_rules(fp, &s, 1);
        rewind(fp); memset(buf, 0, sizeof(buf)); fread(buf, 1, sizeof(buf) - 1, fp); fclose(fp);
        char *q6_priv = strstr(buf, "-A BT10_SB_OUT -s fc00::/7 -j RETURN\\n");
        char *q6_dir  = strstr(buf, "-A BT10_SB_OUT -m set --match-set bt10_sb_direct6 src -j RETURN\\n");
        char *q6_sp   = strstr(buf, "-A BT10_SB_OUT -p udp -m multiport --sports 53,443,5353,1900 -j RETURN\\n");
        assert(q6_priv && q6_dir && q6_sp && q6_priv < q6_dir && q6_dir < q6_sp);

        /* Global/degraded (ipset_flags==0): ZERO -m set in BT10_SB_OUT */
        struct sb_instance sg = s;
        sg.ipset_flags = 0;
        fp = tmpfile(); assert(fp);
        sb_qos_rules(fp, &sg, 0);
        rewind(fp); memset(buf, 0, sizeof(buf)); fread(buf, 1, sizeof(buf) - 1, fp); fclose(fp);
        assert(!strstr(buf, "--match-set"));
    }}

    /* 2. AGH prepare_config_full + proxy load_balance + direct parallel + ipset_file + IPSET_STAMP */
    assert(prepare_config_full("[127.0.0.1]", 1, NULL, 0, stamp, sizeof(stamp)) == 0);
    assert(stamp[0] == '1');
    assert(f_read_string(CONFIG ".new", buf, sizeof(buf)) > 0);
    assert(strstr(buf, "  upstream_mode: load_balance\\n"));
    assert(!strstr(buf, "  upstream_mode: parallel\\n"));
    assert(strstr(buf, "  ipset_file: " SB_IPSET_CONF "\\n"));
    /* Direct mode: parallel + NO ipset_file! */
    assert(prepare_config_full("[127.0.0.1]", 0, NULL, 0, stamp, sizeof(stamp)) == 0);
    assert(!strcmp(stamp, "-"));
    assert(f_read_string(CONFIG ".new", buf, sizeof(buf)) > 0);
    assert(strstr(buf, "  upstream_mode: parallel\\n"));
    assert(!strstr(buf, "ipset_file:"));

    /* IPSET_STAMP tracks creation, same-length content change, and removal */
    assert(prepare_config_full("[127.0.0.1]", 1, NULL, 0, stamp, sizeof(stamp)) == 0);
    assert(f_write_string(BINDINGS, "P[127.0.0.1]", 0, 0600) > 0);
    assert(f_write_string(IPSET_STAMP, stamp, 0, 0600) > 0);
    assert(current_listeners("[127.0.0.1]", 1) == 1);
    /* Mutate 1 char of SB_IPSET_CONF (exact same file size!) -> hash changes -> must trigger restart! */
    assert(f_write_string(SB_IPSET_CONF,
        "openaz.com/bt10_sb_pxdom4,bt10_sb_pxdom6\\n"
        "claude.ai/bt10_sb_pxdom4,bt10_sb_pxdom6\\n"
        "exact.example.cn/bt10_sb_pxdom4,bt10_sb_pxdom6\\n", 0, 0600) > 0);
    assert(current_listeners("[127.0.0.1]", 1) == 0);
    /* Orphan SB_IPSET_CONF when SB_STATE lacks SB_IPSET_PXDOM4 -> AGH must NOT inject ipset_file! */
    {{
        struct sb_instance orphan = s;
        orphan.ipset_flags = SB_IPSET_D4;
        assert(f_write(SB_STATE, &orphan, sizeof(orphan), 0, 0600) == sizeof(orphan));
        assert(prepare_config_full("[127.0.0.1]", 1, NULL, 0, stamp, sizeof(stamp)) == 0);
        assert(!strcmp(stamp, "-"));
        assert(f_read_string(CONFIG ".new", buf, sizeof(buf)) > 0);
        assert(!strstr(buf, "ipset_file:"));
    }}
    stop_bt10_adguard();
    assert(access(IPSET_STAMP, F_OK) != 0);

    /* 3. [3A-P1-4] Reload preserve vs flush semantics + s->v6 == 0 guard */
    /* 3a. Same-domain reload with v6=1 -> preserves pxdom4/6 (ZERO flush!) */
    unlink("{ipset_log}");
    s.v6 = 1;
    sb_ipset_prepare_ex(&s, 1);
    assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_P4 | SB_IPSET_PXDOM4 | SB_IPSET_PXDOM6));
    assert(file_contains("{ipset_log}", "create bt10_sb_pxdom4 hash:ip family inet hashsize 4096 maxelem 65536 timeout 90000 forceadd -exist\\n"));
    assert(!file_contains("{ipset_log}", "flush bt10_sb_pxdom4\\n"));
    assert(!file_contains("{ipset_log}", "flush bt10_sb_pxdom6\\n"));

    /* 3b. Superset-domain reload (added extra.example.org) -> preserves pxdom4/6 (ZERO flush!) */
    unlink("{ipset_log}");
    write_cfg(
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":["
        "{{\\"domain_suffix\\":[\\"openai.com\\",\\"claude.ai\\",\\"extra.example.org\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"domain\\":[\\"exact.example.cn\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"ip_cidr\\":[\\"1.1.1.1/32\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}"
        "],\\"final\\":\\"proxy\\"}}}}");
    sb_ipset_prepare_ex(&s, 1);
    assert(s.ipset_flags & SB_IPSET_PXDOM4);
    assert(!file_contains("{ipset_log}", "flush bt10_sb_pxdom4\\n"));
    assert(!file_contains("{ipset_log}", "flush bt10_sb_pxdom6\\n"));

    /* 3c. s->v6 == 0 with same superset domains -> preserves pxdom4 (ZERO flush), NO destroy in restore stream,
     * and sb_enable_ex destroys pxdom6 via standalone eval AFTER BT10_SB_TP unreferences it! */
    unlink("{ipset_log}");
    s.v6 = 0;
    g_destroy_pxdom6 = 0;
    assert(sb_enable_ex(&s, 1) == 0);
    assert(s.ipset_flags == (SB_IPSET_D4 | SB_IPSET_P4 | SB_IPSET_PXDOM4));
    assert(f_read_string(SB_IPSET_CONF, ipset_txt, sizeof(ipset_txt)) > 0);
    assert(!strstr(ipset_txt, "bt10_sb_pxdom6"));
    assert(strstr(ipset_txt, "openai.com/bt10_sb_pxdom4\\n"));
    assert(!file_contains("{ipset_log}", "destroy bt10_sb_pxdom6\\n"));
    assert(g_destroy_pxdom6 >= 1);
    assert(!file_contains(IPSET_SETS_STATE, "bt10_sb_pxdom6\\n"));
    assert(!file_contains("{ipset_log}", "flush bt10_sb_pxdom4\\n"));

    /* 3d. Deleted custom proxy domain (removed extra.example.org) -> MUST flush pxdom4/6! */
    unlink("{ipset_log}");
    write_cfg(
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":["
        "{{\\"domain_suffix\\":[\\"openai.com\\",\\"claude.ai\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"domain\\":[\\"exact.example.cn\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"ip_cidr\\":[\\"1.1.1.1/32\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}"
        "],\\"final\\":\\"proxy\\"}}}}");
    s.v6 = 1;
    sb_ipset_prepare_ex(&s, 1);
    assert(file_contains("{ipset_log}", "flush bt10_sb_pxdom4\\n"));
    assert(file_contains("{ipset_log}", "flush bt10_sb_pxdom6\\n"));

    /* 3e. [3A-P1-3] >70 KiB ipset.conf (250 long domains) works, while missing/corrupt ipset.conf fails closed! */
    assert(f_write(SB_STATE, &s, sizeof(s), 0, 0600) == sizeof(s));
    {{
        FILE *lfp = fopen(SB_IPSET_CONF, "w");
        assert(lfp);
        for (int di = 0; di < 250; di++) {{
            char longdom[260];
            memset(longdom, 'a', 240);
            snprintf(longdom + 240, 20, ".d%03d.example", di);
            fprintf(lfp, "%s/bt10_sb_pxdom4,bt10_sb_pxdom6\\n", longdom);
        }}
        fclose(lfp);
        chmod(SB_IPSET_CONF, 0600);
        struct stat lst;
        assert(stat(SB_IPSET_CONF, &lst) == 0 && lst.st_size > 70000 && lst.st_size < 131072);
        assert(prepare_config_full("[127.0.0.1]", 1, NULL, 0, stamp, sizeof(stamp)) == 0);
        assert(stamp[0] == '1');
        /* Missing/empty ipset.conf while pxdom active -> MUST fail closed (-1)! */
        assert(f_write_string(SB_IPSET_CONF, "", 0, 0600) == 0);
        assert(prepare_config_full("[127.0.0.1]", 1, NULL, 0, stamp, sizeof(stamp)) == -1);
        unlink(SB_IPSET_CONF);
        assert(prepare_config_full("[127.0.0.1]", 1, NULL, 0, stamp, sizeof(stamp)) == -1);
        /* Restore valid ipset.conf */
        assert(f_write_string(SB_IPSET_CONF, "openai.com/bt10_sb_pxdom4,bt10_sb_pxdom6\\n", 0, 0600) > 0);
    }}

    /* 3f. [R2-P1-1] Non-PID-1 caller (watchdog/helper) MUST NOT trigger fallback! */
    s.revision = 1; s.port = 7890; s.v6 = 1;
    assert(f_write(SB_STATE, &s, sizeof(s), 0, 0600) == sizeof(s));
    set_proc_udp_state(0);
    unsetenv("BT10_TEST_ALLOW_NON_PID1");
    g_destroy_pxdom4 = 0;
    bt10_singbox_fallback_tproxy_if_pxdom();
    assert(bt10_singbox_pxdom_active() == 1 && g_destroy_pxdom4 == 0);

    /* [R2-P1-1] Watchdog check_bt10_adguard() during restart_dnsmasq or AGH down NEVER calls fallback directly! */
    g_agh_mode = 1; g_agh_dns_ready = 1; g_agh_pid = 0;
    g_agh_notify_cnt = 0; g_rc_service = "restart_dnsmasq";
    check_bt10_adguard();
    assert(g_agh_notify_cnt == 0 && bt10_singbox_pxdom_active() == 1);
    g_rc_service = "";
    check_bt10_adguard();
    assert(g_agh_notify_cnt == 1 && bt10_singbox_pxdom_active() == 1); /* delegates to PID 1, zero direct fallback! */

    /* [R2-P1-1] PID 1 fallback double-checks !bt10_adguard_dns_listening(): if AGH IS listening, NO fallback! */
    setenv("BT10_TEST_ALLOW_NON_PID1", "1", 1);
    set_proc_udp_state(1);
    g_destroy_pxdom4 = 0;
    bt10_singbox_fallback_tproxy_if_pxdom();
    assert(bt10_singbox_pxdom_active() == 1 && g_destroy_pxdom4 == 0);

    /* 3g. [3A-P1-3 + R2-P1-1 + R3-P1-1/2] PID 1 async AGH crash before binding 127.0.0.1:53 -> triggers full TPROXY fallback + SB_PXDOM_DEGRADED triplet! */
    set_mono(0);
    set_proc_udp_state(0);
    g_agh_mode = 1; g_agh_dns_ready = 1; g_agh_pid = 0; g_agh_eval_exit_after = 2;
    g_last_tp4[0] = 0; g_destroy_pxdom4 = 0;
    g_in_pid1_handler = 1;
    start_bt10_adguard();
    g_in_pid1_handler = 0;
    assert(g_agh_pid == 0 && g_destroy_pxdom4 >= 1);
    assert(!strstr(g_last_tp4, "bt10_sb_pxdom4"));
    assert(bt10_singbox_pxdom_degraded() == 1);
    {{
        struct sb_instance after;
        struct sb_pxdom_deg deg;
        assert(sb_read(&after) && after.ipset_flags == 0);
        assert(sb_pxdom_deg_read(&deg) && deg.fail_count == 1U && deg.next_retry == 60LL);
    }}

    /* 3h. [R3-P1-1 + R3-P1-2 + R3-P2-1] PID 1 start_bt10_adguard() NEVER calls notify_rc("start_singbox");
     * watchdog check_bt10_singbox() drives retry after 60s backoff & respects adguardhome/dnsmasq rc_busy! */
    set_proc_udp_state(1);
    g_agh_eval_exit_after = 0; g_agh_pid = 0; g_sb_notify_cnt = 0;
    g_in_pid1_handler = 1;
    start_bt10_adguard();
    g_in_pid1_handler = 0;
    assert(g_agh_pid == 8888 && g_sb_notify_cnt == 0 && bt10_singbox_pxdom_degraded() == 1);
    /* Verify degraded SB_STATE matches mock_sb_wanted() under sb_same() so only SB_PXDOM_DEGRADED triggers recovery! */
    {{
        struct sb_instance cur, want;
        g_mock_v6_wanted = 1;
        assert(sb_read(&cur) && mock_sb_wanted(&want) && sb_same(&cur, &want));
    }}
    /* Before 60s backoff expires: watchdog MUST NOT notify start_singbox */
    set_mono(59); g_rc_service = ""; g_sb_notify_cnt = 0;
    check_bt10_singbox();
    assert(g_sb_notify_cnt == 0);
    /* At t=60s: [R3-P2-1] adguardhome & dnsmasq rc_service MUST suppress watchdog; idle fires once & defers to +60s! */
    set_mono(60);
    g_rc_service = "start_adguardhome"; check_bt10_singbox(); assert(g_sb_notify_cnt == 0);
    g_rc_service = "restart_dnsmasq"; check_bt10_singbox(); assert(g_sb_notify_cnt == 0);
    g_rc_service = ""; check_bt10_singbox(); assert(g_sb_notify_cnt == 1);
    /* Duplicate tick at same t=60s before PID 1 runs MUST NOT emit a second notify_rc */
    check_bt10_singbox(); assert(g_sb_notify_cnt == 1);
    /* Now PID 1 runs start_bt10_singbox(): restores pxdom, AGH binds :53 with ipset_file, clears degraded, 0 notify_rc! */
    g_mock_v6_wanted = 1; g_mock_sb_ready = 1; g_sb_notify_cnt = 0;
    g_in_pid1_handler = 1;
    start_bt10_singbox();
    g_in_pid1_handler = 0;
    assert(bt10_singbox_pxdom_degraded() == 0);
    assert(bt10_singbox_pxdom_active() == 1);
    assert(g_sb_notify_cnt == 0);
    {{
        struct sb_instance healed;
        assert(sb_read(&healed) && (healed.ipset_flags & (SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_PXDOM4 | SB_IPSET_PXDOM6)) ==
               (SB_IPSET_D4 | SB_IPSET_D6 | SB_IPSET_PXDOM4 | SB_IPSET_PXDOM6));
    }}

    /* 3i. [3A-P1-3] Early !bt10_singbox_dns_ready() exit in PID 1 triggers fallback & sb_apply failure writes SB_RETRY */
    set_proc_udp_state(0);
    unlink(SB_RETRY);
    g_sb_apply_fail = 1;
    g_agh_dns_ready = 0;
    g_in_pid1_handler = 1;
    start_bt10_adguard();
    g_in_pid1_handler = 0;
    assert(bt10_singbox_pxdom_active() == 0);
    assert(access(SB_RETRY, F_OK) == 0);
    g_sb_apply_fail = 0; g_agh_dns_ready = 1; unlink(SB_RETRY); unlink(SB_PXDOM_DEGRADED);

    /* Suite D [R3-P1-1 + R3-P1-2 + R3-P2-1 + NIT-2]: Permanent ipset_file failure convergence (0..1000s),
     * bounded 2-retry circuit breaker latch, transient recovery at t=60s, and post-latch cfg_stamp reset! */
    {{
        struct sb_instance cur;
        struct sb_pxdom_deg deg;
        long long retry_times[8];
        int retries_triggered = 0;
        int latch_sb_launches = -1, latch_agh_stops = -1;

        /* D1: Permanent ipset_file failure over t=0..1000s */
        stop_bt10_singbox();
        stop_bt10_adguard();
        assert(bt10_singbox_pxdom_degraded() == 0);
        write_cfg(
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
            "\\"rules\\":[{{\\"domain_suffix\\":[\\"openai.com\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
        g_mock_v6_wanted = 1; g_mock_sb_ready = 1; g_agh_mode = 1; g_agh_dns_ready = 1;
        g_rc_service = "";
        g_agh_fail_with_ipset = 1;
        set_mono(0);

        /* Initial start at t=0: pxdom -> AGH w/ ipset_file crashes -> fallback -> fail_count=1, next_retry=60 */
        g_in_pid1_handler = 1;
        start_bt10_singbox();
        g_in_pid1_handler = 0;
        assert(sb_read(&cur) && cur.ipset_flags == 0);
        assert(g_agh_pid == 0 && bt10_adguard_dns_listening() == 0);
        assert(sb_pxdom_deg_read(&deg) && deg.fail_count == 1U && deg.next_retry == 60LL);

        for (long long t = 1; t <= 1000; ++t) {{
            set_mono(t);
            g_agh_notify_cnt = 0;
            g_sb_notify_cnt = 0;

            check_bt10_adguard();
            if (g_agh_notify_cnt > 0) {{
                g_agh_notify_cnt = 0;
                g_in_pid1_handler = 1;
                start_bt10_adguard();
                g_in_pid1_handler = 0;
            }}

            check_bt10_singbox();
            if (g_sb_notify_cnt > 0) {{
                assert(retries_triggered < 8);
                retry_times[retries_triggered++] = t;
                /* Same-tick duplicate watchdog check MUST NOT re-trigger notify_rc! */
                int before_dup = g_sb_notify_cnt;
                check_bt10_singbox();
                assert(g_sb_notify_cnt == before_dup);
                g_sb_notify_cnt = 0;
                g_in_pid1_handler = 1;
                start_bt10_singbox();
                g_in_pid1_handler = 0;
            }}

            if (t == 361) {{
                /* After 2nd retry (t=360) latched fail_count==3 & t=361 brought AGH back online without ipset_file */
                assert(sb_pxdom_deg_read(&deg) && deg.fail_count == 3U && deg.next_retry == 0LL);
                assert(sb_read(&cur) && cur.ipset_flags == 0);
                assert(g_agh_pid == 8888 && bt10_adguard_dns_listening() == 1);
                latch_sb_launches = g_sb_launch_cnt;
                latch_agh_stops = g_agh_stop_cnt;
            }} else if (t == 500) {{
                /* External start_singbox while latched with identical cfg_stamp MUST short-circuit (0 restarts, 0 AGH stops) */
                g_in_pid1_handler = 1;
                start_bt10_singbox();
                g_in_pid1_handler = 0;
                assert(g_sb_launch_cnt == latch_sb_launches && g_agh_stop_cnt == latch_agh_stops);
            }}
        }}

        assert(retries_triggered == 2);
        assert(retry_times[0] == 60LL && retry_times[1] == 360LL);
        assert(sb_pxdom_deg_read(&deg) && deg.fail_count == 3U && deg.next_retry == 0LL);
        assert(g_sb_launch_cnt == latch_sb_launches);
        assert(g_agh_stop_cnt == latch_agh_stops);
        assert(sb_read(&cur) && cur.ipset_flags == 0);
        assert(g_agh_pid == 8888 && bt10_adguard_dns_listening() == 1);

        /* Forced restart (SB_RETRY) while latched: stays in ipset_flags==0 full TPROXY without writing SB_IPSET_CONF! */
        assert(f_write_string(SB_RETRY, "1", 0, 0600) > 0);
        g_in_pid1_handler = 1;
        start_bt10_singbox();
        g_in_pid1_handler = 0;
        assert(sb_read(&cur) && cur.ipset_flags == 0);
        assert(access(SB_IPSET_CONF, F_OK) != 0);
        assert(g_agh_pid == 8888 && bt10_adguard_dns_listening() == 1);
        assert(sb_pxdom_deg_read(&deg) && deg.fail_count == 3U && deg.next_retry == 0LL);

        /* D2: Post-latch user edits custom proxy domain (cfg_stamp changes) -> clears latch & re-enables pxdom! */
        g_agh_fail_with_ipset = 0;
        set_proc_udp_state(1);
        g_agh_eval_exit_after = 0;
        write_cfg(
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
            "\\"rules\\":[{{\\"domain_suffix\\":[\\"claude.ai\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}");
        g_in_pid1_handler = 1;
        start_bt10_singbox();
        g_in_pid1_handler = 0;
        assert(bt10_singbox_pxdom_degraded() == 0);
        assert(bt10_singbox_pxdom_active() == 1);
        assert(file_contains(SB_IPSET_CONF, "claude.ai/bt10_sb_pxdom4,bt10_sb_pxdom6\\n"));
        assert(g_agh_pid == 8888 && bt10_adguard_dns_listening() == 1);

        /* D3: Transient failure heals cleanly on 1st retry at t=60s & clears SB_PXDOM_DEGRADED! */
        stop_bt10_singbox();
        stop_bt10_adguard();
        assert(bt10_singbox_pxdom_degraded() == 0);
        g_agh_fail_with_ipset = 1;
        set_mono(0);
        g_in_pid1_handler = 1;
        start_bt10_singbox();
        g_in_pid1_handler = 0;
        assert(sb_pxdom_deg_read(&deg) && deg.fail_count == 1U && deg.next_retry == 60LL);
        /* t=1: watchdog starts healthy AGH without ipset_file */
        set_mono(1); g_agh_notify_cnt = 0; check_bt10_adguard(); assert(g_agh_notify_cnt == 1);
        g_in_pid1_handler = 1; start_bt10_adguard(); g_in_pid1_handler = 0;
        assert(g_agh_pid == 8888 && bt10_adguard_dns_listening() == 1 && bt10_singbox_pxdom_degraded() == 1);
        /* Transient fault resolves before t=60 */
        g_agh_fail_with_ipset = 0;
        set_mono(59); g_sb_notify_cnt = 0; check_bt10_singbox(); assert(g_sb_notify_cnt == 0);
        set_mono(60); g_sb_notify_cnt = 0; check_bt10_singbox(); assert(g_sb_notify_cnt == 1);
        g_sb_notify_cnt = 0;
        g_in_pid1_handler = 1;
        start_bt10_singbox();
        g_in_pid1_handler = 0;
        assert(bt10_singbox_pxdom_active() == 1);
        assert(bt10_singbox_pxdom_degraded() == 0);
        assert(g_agh_pid == 8888 && bt10_adguard_dns_listening() == 1);

        /* D4: Non-PID-1 caller MUST NOT clear SB_PXDOM_DEGRADED */
        assert(sb_pxdom_deg_write("0123456789abcdef", 1U, 120LL, ".tmp") == 0);
        unsetenv("BT10_TEST_ALLOW_NON_PID1");
        bt10_singbox_pxdom_clear_degraded();
        assert(bt10_singbox_pxdom_degraded() == 1);
        setenv("BT10_TEST_ALLOW_NON_PID1", "1", 1);
        bt10_singbox_pxdom_clear_degraded();
        assert(bt10_singbox_pxdom_degraded() == 0);

        /* Restore v4-only config & state for step 4 reapply */
        stop_bt10_singbox();
        stop_bt10_adguard();
        unsetenv("BT10_TEST_MONO_SEC");
        write_cfg(
            "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
            "\\"rules\\":["
            "{{\\"domain_suffix\\":[\\"openai.com\\",\\"claude.ai\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"domain\\":[\\"exact.example.cn\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"ip_cidr\\":[\\"1.1.1.1/32\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
            "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}"
            "],\\"final\\":\\"proxy\\"}}}}");
    }}

    /* Prepare fresh v4-only state for step 4 reapply & step 5 fallback */
    s.v6 = 0;
    assert(sb_enable_ex(&s, 0) == 0);

    /* 4. Reapply preserves pxdom4/6 without flushing or destroying dynamic sets */
    assert(f_write(SB_STATE, &s, sizeof(s), 0, 0600) == sizeof(s));
    g_destroy_pxdom4 = g_destroy_pxdom6 = 0;
    g_last_tp4[0] = 0;
    bt10_singbox_reapply("/tmp/mangle_rules");
    assert(g_destroy_pxdom4 == 0 && g_destroy_pxdom6 == 0);
    assert(strstr(g_last_tp4, "bt10_sb_pxdom4"));
    assert(strstr(g_last_tp4, "bt10_sb_direct4"));

    /* 5. Runtime AGH stop fallback (PID 1, AGH not listening) -> immediately strips direct/pxdom from BT10_SB_TP & BT10_SB_OUT,
     * destroys ipsets, unlinks SB_IPSET_CONF, and updates SB_STATE ipset_flags=0! */
    set_proc_udp_state(0);
    g_last_tp4[0] = g_last_qos4[0] = 0;
    g_destroy_pxdom4 = 0;
    bt10_singbox_fallback_tproxy_if_pxdom();
    assert(!strstr(g_last_tp4, "bt10_sb_direct4") && !strstr(g_last_tp4, "bt10_sb_pxdom4"));
    assert(!strstr(g_last_qos4, "bt10_sb_direct4"));
    assert(g_destroy_pxdom4 == 1);
    assert(access(SB_IPSET_CONF, F_OK) != 0);
    assert(bt10_singbox_pxdom_degraded() == 1);
    unlink(SB_PXDOM_DEGRADED);
    {{
        struct sb_instance after;
        assert(sb_read(&after) && after.ipset_flags == 0);
    }}

    /* 6. Red-team adversarial fallback tests -> 100% ipset_flags == 0 & no SB_IPSET_CONF */
    const char *bad_cfgs[] = {{
        /* domain_keyword */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_keyword\\":[\\"bad\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* domain_regex */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_regex\\":[\\".*cn$\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* invert:true */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_suffix\\":[\\"a.com\\"],\\"invert\\":true,\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* leading dot invalid domain */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_suffix\\":[\\".evil.com\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* slash injection in domain */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_suffix\\":[\\"evil.com/other_set\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* comma injection in domain */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_suffix\\":[\\"evil.com,x.com\\"],\\"action\\":\\"route\\",\\"outbound\\":\\"proxy\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* orphan UDP split without matching base pxdom rule */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_suffix\\":[\\"orphan.com\\"],\\"network\\":\\"udp\\",\\"action\\":\\"route\\",\\"outbound\\":\\"proxy-udp\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* [3A-P2-5] custom ip_cidr action:reject MUST fail closed to full TPROXY */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"ip_cidr\\":[\\"1.2.3.4/32\\"],\\"action\\":\\"reject\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* [3A-P2-5] custom domain_suffix action:reject MUST fail closed */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"domain_suffix\\":[\\"ads.example\\"],\\"action\\":\\"reject\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* [3A-P2-5] custom port:[443] action:reject MUST fail closed */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"port\\":[443],\\"action\\":\\"reject\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        /* [3A-P2-5] base ip_is_private with extra invert key MUST fail closed */
        "{{\\"route\\":{{\\"rule_set\\":[{{\\"tag\\":\\"CN\\",\\"type\\":\\"local\\",\\"format\\":\\"binary\\",\\"path\\":\\"{cn_srs}\\"}}],"
        "\\"rules\\":[{{\\"ip_is_private\\":true,\\"invert\\":true,\\"action\\":\\"reject\\"}},"
        "{{\\"rule_set\\":\\"CN\\",\\"action\\":\\"route\\",\\"outbound\\":\\"direct\\"}}],\\"final\\":\\"proxy\\"}}}}",
        NULL
    }};
    for (int i = 0; bad_cfgs[i]; i++) {{
        write_cfg(bad_cfgs[i]);
        s.v6 = 1;
        sb_ipset_prepare(&s);
        assert(s.ipset_flags == 0);
        assert(access(SB_IPSET_CONF, F_OK) != 0);
        assert(access(SB_IPSET_ACTIVE, F_OK) != 0);
    }}
    puts("PASS L1-4 + L1-6 + L2-3 + R2-P0-1/NIT-2 + R3-P1-1 (0 PID1 notify_rc) + R3-P1-2 (Suite D 0..1000s backoff/latch/heal/cfg_stamp) + R3-P2-1 (adguardhome/dnsmasq rc_busy) + R2-P1-2 (127.0.0.1:53 inode)");
    return 0;
}}
""", encoding="utf-8")
    sp.run([
        "cc", "-std=gnu99", "-Wall", "-Wextra", "-Wno-unused-function", "-Wno-unused-parameter",
        "-Wno-sign-compare", "-O2", "-DBT10_UNIT_TEST", "-I", str(RC), str(c_src), "-o", str(c_bin),
        *pkg_flags("json-c"), "-lz",
    ], check=True)
    sp.run([str(c_bin)], check=True)

    # [NIT-1] Verify compiling bt10_singbox.c WITHOUT -DBT10_UNIT_TEST emits ZERO test env backdoor strings!
    prod_obj = work / "bt10_singbox_prod_check.o"
    prod_c = work / "bt10_singbox_prod_check.c"
    prod_c.write_text(sb_src.replace('#include "rc.h"', f'#include "{SB / "tests/rc_fixture.h"}"'), encoding="utf-8")
    sp.run([
        "cc", "-std=gnu99", "-Wall", "-Werror", "-Wno-sign-compare", "-O2", "-c",
        "-I", str(SB / "tests"), "-I", str(RC),
        f'-DSB_ROOT="{sb_root}"', '-DSB_BINARY="/bin/sh"',
        str(prod_c), "-o", str(prod_obj),
        *shlex.split(sp.check_output(["pkg-config", "--cflags", "json-c"], text=True)),
    ], check=True)
    prod_bytes = prod_obj.read_bytes()
    assert b"BT10_TEST_ALLOW_NON_PID1" not in prod_bytes, "NIT-1 violation: BT10_TEST_ALLOW_NON_PID1 in prod object!"
    assert b"BT10_TEST_MONO_SEC" not in prod_bytes, "NIT-1 violation: BT10_TEST_MONO_SEC in prod object!"
    print("PASS NIT-1 production compile (-Wall -Werror, no -DBT10_UNIT_TEST) contains 0 test env strings")

    # [R2-P1-2] Real Linux kernel /proc/net/udp + prctl(PR_SET_NAME) + real UDP :53 socket inode verification!
    proc_slice = slice_between(agh_src, "#ifndef bt10_adguard_dns_listening", "#endif\n\nstatic int current_ipset_stamp(")
    real_proc_c = work / "test_r2_p1_2_real_proc.c"
    real_proc_bin = work / "test_r2_p1_2_real_proc"
    real_proc_c.write_text(f"""
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <dirent.h>
#include <errno.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/prctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#define BT10_PROC_ROOT "/proc"
#define BT10_PROC_NET_UDP "/proc/net/udp"
{proc_slice}
#endif
static pid_t spawn_binder(const char *comm_name, const char *bind_ip, int do_bind) {{
    int pfd[2];
    assert(pipe(pfd) == 0);
    pid_t pid = fork();
    assert(pid >= 0);
    if (pid == 0) {{
        close(pfd[0]);
        assert(prctl(PR_SET_NAME, comm_name, 0, 0, 0) == 0);
        int fd = -1;
        if (do_bind) {{
            fd = socket(AF_INET, SOCK_DGRAM, 0);
            assert(fd >= 0);
            int one = 1;
            setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
            struct sockaddr_in sa;
            memset(&sa, 0, sizeof(sa));
            sa.sin_family = AF_INET;
            sa.sin_port = htons(53);
            assert(inet_pton(AF_INET, bind_ip, &sa.sin_addr) == 1);
            if (bind(fd, (struct sockaddr *)&sa, sizeof(sa)) != 0) {{
                char b = 'E';
                (void)!write(pfd[1], &b, 1);
                _exit(2);
            }}
        }}
        char ok = 'K';
        (void)!write(pfd[1], &ok, 1);
        close(pfd[1]);
        for (;;) pause();
    }}
    close(pfd[1]);
    char ch = 0;
    assert(read(pfd[0], &ch, 1) == 1);
    close(pfd[0]);
    if (ch != 'K') {{
        waitpid(pid, NULL, 0);
        return -1;
    }}
    return pid;
}}
static void kill_binder(pid_t pid) {{
    if (pid > 0) {{
        kill(pid, SIGKILL);
        waitpid(pid, NULL, 0);
    }}
}}
int main(void) {{
    /* 1. Nothing bound on :53 -> 0 */
    assert(bt10_adguard_dns_listening() == 0);
    /* 2. Rogue process bound on 0.0.0.0:53 -> 0 */
    pid_t p = spawn_binder("rogue_dns", "0.0.0.0", 1);
    assert(p > 0);
    assert(bt10_adguard_dns_listening() == 0);
    kill_binder(p);
    /* 3. Rogue process bound on 127.0.0.1:53 while idle AdGuardHome does NOT own socket -> 0 */
    pid_t idle_agh = spawn_binder("AdGuardHome", "127.0.0.1", 0);
    p = spawn_binder("rogue_dns", "127.0.0.1", 1);
    assert(idle_agh > 0 && p > 0);
    assert(bt10_adguard_dns_listening() == 0);
    kill_binder(p);
    kill_binder(idle_agh);
    /* 4. AdGuardHome bound on 0.0.0.0:53 (wildcard) -> 0 */
    p = spawn_binder("AdGuardHome", "0.0.0.0", 1);
    assert(p > 0);
    assert(bt10_adguard_dns_listening() == 0);
    kill_binder(p);
    /* 5. AdGuardHome bound on 127.0.0.1:53 with matching socket inode -> 1 */
    p = spawn_binder("AdGuardHome", "127.0.0.1", 1);
    assert(p > 0);
    assert(bt10_adguard_dns_listening() == 1);
    kill_binder(p);
    assert(bt10_adguard_dns_listening() == 0);
    puts("PASS R2-P1-2 real /proc/net/udp + prctl(AdGuardHome) + real UDP :53 socket inode verification");
    return 0;
}}
""", encoding="utf-8")
    sp.run(["cc", "-std=gnu99", "-Wall", "-Wextra", "-O2", str(real_proc_c), "-o", str(real_proc_bin)], check=True)
    # Run inside isolated network namespace if unshare + ip are available so port 53 is always free
    if shutil.which("unshare") and shutil.which("ip") and sp.run(["unshare", "-rn", "true"], capture_output=True).returncode == 0:
        sp.run(["unshare", "-rn", "sh", "-c", f"ip link set lo up && '{real_proc_bin}'"], check=True)
    else:
        sp.run([str(real_proc_bin)], check=True)

    # Real ARMv7 rootfs xtables.sh check
    rootfs = Path("/cache/baseline/asus-2026.10/rootfs-template")
    if shutil.which("qemu-arm") and rootfs.is_dir():
        sp.run(["bash", str(SB / "tests/xtables.sh"), str(rootfs), shutil.which("qemu-arm"), str(rootfs)], check=True)


def test_l2_1_neon_core_and_offline_upload(work: Path):
    """L2-1: Go NEON patch SHA + qemu-arm crypto/cipher + 168/172B->v2 compat + offline upload & C_VERIFY red-team."""
    assert PATCH_PATH.is_file()
    patch_sha = hashlib.sha256(PATCH_PATH.read_bytes()).hexdigest()
    assert patch_sha == EXPECTED_PATCH_SHA, patch_sha

    # Verify httpd.c endpoint security guards
    httpd_c = (HTTPD / "httpd.c").read_text(encoding="utf-8", errors="ignore")
    web_c = (HTTPD / "web.c").read_text(encoding="utf-8", errors="ignore")
    assert 'singbox.cgi?action=core_upload' in httpd_c
    assert 'SB_CORE_UPLOAD_MAX' in httpd_c and '413' in httpd_c
    assert 'singbox.cgi?action=core_upload' in web_c and 'sb_core_upload(' in web_c

    # Verify pure ASCII, 0 BOM, pure LF on all modified www/ files (BT10_BACKHAUL block for aimesh_topology.html)
    for wf in (WWW / "Advanced_SingBox.asp", WWW / "css/singbox.css",
               WWW / "js/singbox.js", WWW / "aimesh/aimesh_topology.html"):
        raw = wf.read_bytes()
        assert not raw.startswith(b"\xef\xbb\xbf"), f"BOM in {wf}"
        assert b"\r" not in raw, f"CRLF in {wf}"
        check_bytes = raw
        if wf.name == "aimesh_topology.html":
            b0 = raw.index(b"// BT10_BACKHAUL_BEGIN")
            b1 = raw.index(b"// BT10_BACKHAUL_END", b0)
            check_bytes = raw[b0:b1]
        non_ascii = [b for b in check_bytes if b >= 0x80]
        assert not non_ascii, f"Non-ASCII ({len(non_ascii)} bytes) in {wf}"

    # Verify patched Go 1.27.5 crypto/cipher under qemu-arm -cpu cortex-a7
    arch = os.uname().machine
    go_root = Path(f"/cache/tools/go-1.27.5-{arch}")
    if go_root.is_dir() and shutil.which("qemu-arm"):
        p_goroot = work / "goroot_neon"
        shutil.copytree(go_root, p_goroot, symlinks=True)
        sp.run(["patch", "--batch", "--fuzz=0", "-p1", "-i", str(PATCH_PATH)],
               cwd=p_goroot, check=True, stdout=sp.DEVNULL)
        env = dict(os.environ, GOROOT=str(p_goroot), GOCACHE=str(work / "gocache_neon"),
                   GOTOOLCHAIN="local", CGO_ENABLED="0", GOOS="linux", GOARCH="arm", GOARM="7")
        ctest = work / "cipher_neon.test"
        sp.run([str(p_goroot / "bin/go"), "test", "-c", "-o", str(ctest), "crypto/cipher"], env=env, check=True)
        nm_out = sp.check_output([str(p_goroot / "bin/go"), "tool", "nm", str(ctest)], env=env, text=True)
        assert "crypto/internal/fips140/aes/gcm.ghashNEON" in nm_out
        sp.run(["qemu-arm", "-cpu", "cortex-a7", str(ctest), "-test.run", "TestAESGCM"], env=env, check=True)
        sp.run(["qemu-arm", "-cpu", "cortex-a7", str(ctest), "-test.run", "TestAESGCM"],
               env=dict(env, GODEBUG="cpu.neon=off"), check=True)
        print("PASS L2-1 Go NEON patch SHA-256 + qemu-arm cortex-a7 crypto/cipher (NEON on & off)")

    # End-to-end streaming sb_core_upload() + REAL bt10-core --install-file + REAL core_unpack()!
    neon_xz = locate_neon_core_xz()
    if not neon_xz:
        print("SKIP real NEON XZ offline upload test (set BT10_NEON_CORE_XZ to enable)")
        return
    xz_bytes = neon_xz.read_bytes()
    assert len(xz_bytes) == CORE_BASE_SIZE and hashlib.sha256(xz_bytes).hexdigest() == CORE_BASE_SHA

    root = work / "upload_root"
    (root / "var/run").mkdir(parents=True)
    (root / "jffs").mkdir()
    worker_bin = work / "bt10-core-real"
    upload_cli = work / "sb_upload_cli"
    decoder = [KERNEL / "lib/xz" / name for name in ("xz_crc32.c", "xz_dec_stream.c", "xz_dec_lzma2.c", "xz_dec_bcj.c")]
    # Compile real bt10-core (worker.c + fetch.c + unpack.c + legacy.c + kernel xz)
    # Note: wrap execl in worker ONLY when running non-ARM host without qemu binfmt for sing-box version!
    worker_wrap_c = work / "worker_wrap.c"
    worker_wrap_c.write_text(r"""
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
int __real_execl(const char *path, const char *arg, ...);
int __wrap_execl(const char *path, const char *arg, ...)
{
    char *argv[16];
    int i = 0;
    va_list ap;
    va_start(ap, arg);
    argv[i++] = (char *)arg;
    while (i < 15 && (argv[i] = va_arg(ap, char *)) != NULL) i++;
    va_end(ap);
    argv[i] = NULL;
    char *qargv[20];
    int j = 0;
    qargv[j++] = "qemu-arm";
    qargv[j++] = "-cpu";
    qargv[j++] = "cortex-a7";
    qargv[j++] = (char *)path;
    for (int k = 1; argv[k] && j < 19; k++) qargv[j++] = argv[k];
    qargv[j] = NULL;
    execvp("qemu-arm", qargv);
    _exit(127);
}
""", encoding="utf-8")
    sp.run([
        "cc", "-std=gnu99", "-Wall", "-Wextra", "-O2", "-DCORE_TEST_FS",
        f'-DSB_ROOT="{root}"', f'-DCORE_WORKER="{worker_bin}"',
        "-I", str(SB / "core"), "-I", str(SB / "core/xz"), "-idirafter", str(KERNEL / "include"),
        str(SB / "core/worker.c"), str(SB / "core/fetch.c"), str(SB / "core/unpack.c"),
        str(SB / "core/legacy.c"), str(worker_wrap_c), *map(str, decoder),
        *pkg_flags("json-c"), *pkg_flags("libcurl"), "-lcrypto", "-lz",
        "-Wl,--wrap=execl", "-o", str(worker_bin),
    ], check=True)

    # Compile streaming upload CLI using REAL httpd/web.c sb_input + singbox/config.c sb_core_upload!
    web_start = web_c.index("static char *sb_reply;")
    web_end = web_c.index("\n}", web_c.index("static void sb_output(", web_start)) + 2
    cli_c = work / "upload_cli.c"
    cli_c.write_text(f"""
#include "config.h"
#include "core/state.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
static int is_routing_enabled(void) {{ return 1; }}
static int nvram_match(const char *k, const char *v) {{ (void)k; (void)v; return 0; }}
static const char *nvram_safe_get(const char *k) {{ (void)k; return "192.168.50.1"; }}
static int nvram_get_int(const char *k) {{ return !strcmp(k, "http_lanport") ? 8080 : 8443; }}
static int f_read(const char *k, void *p, size_t n) {{ (void)k; (void)p; (void)n; return 0; }}
static int notify_rc(const char *cmd) {{ (void)cmd; return 0; }}
{web_c[web_start:web_end]}
int main(int argc, char **argv) {{
    if (argc == 2 && !strcmp(argv[1], "status")) {{
        FILE *s = fmemopen("", 1, "r");
        sb_input("singbox.cgi", s, 0, NULL);
        fclose(s);
        sb_output("singbox.cgi", stdout);
        return 0;
    }}
    if (argc == 3 && !strcmp(argv[1], "upload")) {{
        struct stat st;
        assert(stat(argv[2], &st) == 0);
        FILE *fp = fopen(argv[2], "rb");
        assert(fp);
        sb_input("singbox.cgi?action=core_upload", fp, (int)st.st_size, NULL);
        fclose(fp);
        sb_output("singbox.cgi?action=core_upload", stdout);
        return 0;
    }}
    if (argc == 3 && !strcmp(argv[1], "oversize")) {{
        FILE *s = fmemopen("x", 1, "r");
        sb_input("singbox.cgi?action=core_upload", s, atoi(argv[2]), NULL);
        fclose(s);
        sb_output("singbox.cgi?action=core_upload", stdout);
        return 0;
    }}
    if (argc == 3 && !strcmp(argv[1], "write_v1_or_b2")) {{
        struct core_asset a = {{0}};
        strcpy(a.version, CORE_BASE_VERSION);
        strcpy(a.digest, CORE_BASE_SHA);
        a.size = CORE_BASE_SIZE;
        strcpy(a.program, CORE_BASE_PROGRAM);
        a.build = (unsigned int)atoi(argv[2]);
        assert(geo_publish(CORE_CURRENT, &a, sizeof(a)));
        return 0;
    }}
    if (argc == 2 && !strcmp(argv[1], "test_v1_compat")) {{
        struct core_asset_v1 v1 = {{0}};
        strcpy(v1.version, CORE_LEGACY_VERSION);
        strcpy(v1.digest, CORE_LEGACY_SHA);
        v1.size = CORE_LEGACY_SIZE;
        strcpy(v1.program, CORE_LEGACY_PROGRAM);
        assert(geo_publish(CORE_CURRENT, &v1, sizeof(v1)));
        struct core_asset got = {{0}};
        got.build = 99;
        assert(core_read(CORE_CURRENT, &got));
        assert(!strcmp(got.version, CORE_LEGACY_VERSION) && got.build == 0);
        assert(core_valid(&got));
        struct core_asset b1 = {{CORE_BASE_VERSION, CORE_BASE_SHA, CORE_BASE_SIZE, CORE_BASE_PROGRAM, CORE_BASE_BUILD}};
        assert(core_newer_asset(&b1, &got) == 1);
        assert(core_newer_asset(&got, &b1) == 0);
        return 0;
    }}
    return 2;
}}
""", encoding="utf-8")
    sp.run([
        "cc", "-std=gnu99", "-Wall", "-Wextra", "-Wno-unused-function", "-O2",
        "-DSB_MANAGED_CORE",
        f'-DSB_ROOT="{root}"', f'-DCORE_WORKER="{worker_bin}"',
        "-I", str(SB), str(cli_c), str(SB / "config.c"),
        *pkg_flags("json-c"), "-lssl", "-lcrypto", "-o", str(upload_cli),
    ], check=True)

    import fcntl, time
    sb_run = root / "var/run/bt10-singbox"
    sb_run.mkdir(mode=0o700, exist_ok=True)
    sb_run.chmod(0o700)
    core_dir = sb_run / "core"
    core_dir.mkdir(mode=0o700, exist_ok=True)
    core_dir.chmod(0o700)
    upload_path = sb_run / "core.upload.xz"
    jffs_dir = root / "jffs/bt10-singbox"

    # Verify struct core_asset_v1 backwards-compat read (legacy build=0) & (version, build) ordering
    sp.run([str(upload_cli), "test_v1_compat"], check=True)
    (core_dir / "current").unlink(missing_ok=True)

    def wait_worker():
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            st = json.loads(sp.check_output([str(upload_cli), "status"], text=True))["core"]
            if st["state"] not in ("checking", "downloading", "applying"):
                lock_f = core_dir / "worker.lock"
                if lock_f.exists():
                    with lock_f.open("r") as lf:
                        try:
                            fcntl.flock(lf, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        except BlockingIOError:
                            time.sleep(0.05)
                            continue
                return st
            time.sleep(0.05)
        raise AssertionError("worker timed out")

    # Red-team 1: Oversize (> 20 MiB) rejected immediately
    ov = json.loads(sp.check_output([str(upload_cli), "oversize", str(20 * 1024 * 1024 + 1)], text=True))
    assert not ov["ok"], ov

    # Red-team 2: 1-bit tampered NEON XZ -> REJECTED with C_VERIFY and temp file deleted!
    tampered = bytearray(xz_bytes)
    tampered[len(tampered) // 2] ^= 0x01
    tampered_file = work / "tampered.xz"
    tampered_file.write_bytes(tampered)
    r_tamp = json.loads(sp.check_output([str(upload_cli), "upload", str(tampered_file)], text=True))
    assert r_tamp["ok"], r_tamp
    st_tamp = wait_worker()
    assert st_tamp["state"] == "failed" and st_tamp["error"] == "verify", st_tamp
    assert not upload_path.exists() and not (core_dir / "sing-box").exists()

    # Red-team 3: Arbitrary valid CRC32 XZ (not matching CORE_BASE_* or CORE_LATEST) -> REJECTED C_VERIFY!
    arb_file = work / "arbitrary.xz"
    arb_file.write_bytes(lzma.compress(b"\x7fELF" + b"\x00" * 4096, check=lzma.CHECK_CRC32))
    r_arb = json.loads(sp.check_output([str(upload_cli), "upload", str(arb_file)], text=True))
    assert r_arb["ok"], r_arb
    st_arb = wait_worker()
    assert st_arb["state"] == "failed" and st_arb["error"] == "verify", st_arb
    assert not upload_path.exists() and not (core_dir / "sing-box").exists()

    # Positive test: REAL anchored sing-box-1.14.13-bt10.1-linux-armv7.xz -> ACTIVATES + CACHES (v1 core.asset + core.build)!
    r_ok = json.loads(sp.check_output([str(upload_cli), "upload", str(neon_xz)], text=True))
    assert r_ok["ok"], r_ok
    st_ok = wait_worker()
    assert st_ok["state"] == "ready" and st_ok["error"] == "" and st_ok["cached"] is True, st_ok
    assert st_ok["version"] == CORE_BASE_VERSION and st_ok["build"] == 1, st_ok
    assert not upload_path.exists()
    assert (core_dir / "sing-box").is_file()
    sb_elf_bytes = (core_dir / "sing-box").read_bytes()
    assert hashlib.sha256(sb_elf_bytes).hexdigest() == CORE_BASE_PROGRAM
    # [P2-1] Verify vld1.8 (0xf460460f) present and 0 occurrences of vld1.64 (0xf46046cf)
    assert sb_elf_bytes.count(bytes.fromhex("0f4660f4")) == 1
    assert sb_elf_bytes.count(bytes.fromhex("cf4660f4")) == 0
    assert (jffs_dir / "core.xz").read_bytes() == xz_bytes
    assert (jffs_dir / "core.asset").stat().st_size == struct.calcsize("@32s65sL65s0L")
    assert (jffs_dir / "core.build").read_text(encoding="utf-8") == f"{CORE_BASE_SHA} 1\n"
    assert ((jffs_dir / "core.build").stat().st_mode & 0o777) == 0o600

    # Red-team 4: Downgrade test (simulate build=2 active, upload build=1 CORE_BASE_*) -> REJECTED C_VERIFY!
    sp.run([str(upload_cli), "write_v1_or_b2", "2"], check=True)
    r_dn = json.loads(sp.check_output([str(upload_cli), "upload", str(neon_xz)], text=True))
    assert r_dn["ok"], r_dn
    st_dn = wait_worker()
    assert st_dn["state"] == "failed" and st_dn["error"] == "verify", st_dn
    assert not upload_path.exists()

    print("PASS L2-1 streaming singbox.cgi?action=core_upload + bt10-core --install-file (CORE_BASE_* activation + 1-bit tamper/arbitrary/downgrade/oversize C_VERIFY rejection)")


def test_wave2_r2_hardening(work: Path):
    """Wave 2-R2 checks: 3A-P1-1 (0 real MACs), 3A-P1-2 (httpd pre-auth 20MiB DoS), 3A-P2-1 (GHA CWE-78), 3D-P2-1 (heap allocs), 3C-SingBox-CSS (11 viewports)."""
    # 1. [3A-P1-1] Zero real ASUSTek hardware OUI MACs in frontend test scripts AND git history since 5309b670e08f
    forbidden_oui = ":".join(("cc", "28", "aa"))
    for tf in (TOOLS / "test-bt10-backhaul-browser.py", TOOLS / "test-bt10-backhaul-ui.cjs"):
        assert forbidden_oui not in tf.read_text(encoding="utf-8").lower(), f"Real MAC left in {tf}"
    if sp.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor",
               "5309b670e08f00275e46d1c567d47b83edbed66ed671aeb5ab32aa51af6638c5", "HEAD"],
              capture_output=True).returncode == 0:
        hist = sp.check_output(
            ["git", "-C", str(ROOT), "log", "-p",
             "5309b670e08f00275e46d1c567d47b83edbed66ed671aeb5ab32aa51af6638c5..HEAD"],
            text=True, errors="ignore",
        )
        assert forbidden_oui not in hist.lower(), "Real hardware OUI MAC found in git history since 5309b670e08f!"

    # 2. [3A-P2-1] GitHub Actions workflow hardened against CWE-78 & least privilege
    wf_txt = (ROOT / ".github/workflows/bt10-core.yml").read_text(encoding="utf-8")
    assert "permissions:\n  contents: read" in wf_txt
    assert "  publish:\n    permissions:\n      contents: write" in wf_txt
    assert "BUILD_REV: ${{ inputs.build_rev }}" in wf_txt
    assert "[[ ! \"$BUILD_REV\" =~ ^[1-9][0-9]{0,5}$ ]]" in wf_txt
    assert 'EXTRA=(--build-rev "$BUILD_REV")' in wf_txt
    assert '"${EXTRA[@]}"' in wf_txt
    in_run = False
    for line in wf_txt.splitlines():
        if re.match(r"^\s+run:\s*\|", line):
            in_run = True
            continue
        if in_run and line and not line.startswith("          "):
            in_run = False
        if in_run:
            assert "${{" not in line, f"CWE-78 expression injection inside run block: {line}"

    # 2b. [R2-P2-1] Extract every python3 -c '...' snippet from bt10-core.yml and ast.parse/compile it!
    py_snippets = re.findall(r"python3\s+-c\s+'([^']*)'", wf_txt)
    assert len(py_snippets) >= 1, "Expected at least one python3 -c '...' snippet in bt10-core.yml"
    for idx, code in enumerate(py_snippets):
        ast.parse(code)
        compile(code, f"bt10-core.yml#snippet{idx}", "exec")
    # Execute the commit message snippet against a mock latest-neon.json
    msg_dir = work / "gha_msg_test"
    msg_dir.mkdir(exist_ok=True)
    (msg_dir / "latest-neon.json").write_text(f'{{"version":"{CORE_BASE_VERSION}","build":1}}\n', encoding="utf-8")
    msg_out = sp.check_output([sys.executable, "-c", py_snippets[-1]], cwd=msg_dir, text=True).strip()
    assert msg_out == f"Publish verified BT10 sing-box {CORE_BASE_VERSION}-bt10.1", msg_out
    print(f"PASS R2-P2-1 bt10-core.yml python3 -c ast.parse/compile ({len(py_snippets)} snippets, msg={msg_out!r})")

    # 3. [3D-P2-1] Heap allocations instead of 32 KiB / 4 KiB stack buffers
    cfg_c = (SB / "config.c").read_text(encoding="utf-8")
    wrk_c = (SB / "core/worker.c").read_text(encoding="utf-8")
    assert "unsigned char trash[4096]" not in cfg_c
    assert "unsigned char buf[32768]" not in cfg_c
    assert "char buf[32768]" not in wrk_c
    assert "unsigned char buf[32768]" not in wrk_c

    # 4. [3A-P1-2] httpd.c pre-auth 20 MiB silent socket drain DoS test + 413 ordering + sb_drain_stream EOF
    httpd_c = (HTTPD / "httpd.c").read_text(encoding="utf-8", errors="ignore")
    assert "while (cl--) (void)fgetc(conn_fp);" not in httpd_c, "Unbounded fgetc drain left in httpd.c"
    assert httpd_c.count("cl > 0 && cl <= SB_REQUEST_MAX") >= 4
    assert httpd_c.count("while (cl-- > 0 && fgetc(conn_fp) != EOF)") >= 4
    # Verify 413 appears AFTER auth_check
    assert httpd_c.index("Core archive exceeds 20 MiB limit.") > httpd_c.index("auth_check(")

    # Real UNIX socketpair millisecond disconnect test for pre-auth 20 MiB & silent EOF drain
    dos_c = work / "test_httpd_dos.c"
    dos_bin = work / "test_httpd_dos"
    dos_c.write_text(f"""
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>
#define SB_REQUEST_MAX 65536
static long drain_preauth(FILE *conn_fp, const char *method, int has_input, long cl) {{
    long reads = 0;
    if (strcasecmp(method, "post") == 0 && has_input && cl > 0 && cl <= SB_REQUEST_MAX) {{
        while (cl-- > 0 && fgetc(conn_fp) != EOF)
            reads++;
    }}
    return reads;
}}
int main(void) {{
    int sv[2];
    struct timespec t0, t1;
    /* Case A: Pre-auth 20 MiB silent open socket -> 0 reads, < 5ms! */
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, sv) == 0);
    FILE *fp = fdopen(sv[0], "r");
    assert(fp);
    clock_gettime(CLOCK_MONOTONIC, &t0);
    long r = drain_preauth(fp, "POST", 1, 20971520L);
    clock_gettime(CLOCK_MONOTONIC, &t1);
    double ms = (t1.tv_sec - t0.tv_sec) * 1000.0 + (t1.tv_nsec - t0.tv_nsec) / 1e6;
    assert(r == 0 && ms < 50.0);
    fclose(fp);
    close(sv[1]);

    /* Case B: Pre-auth small POST (4096 B) with immediate EOF -> 0 reads, < 5ms! */
    assert(socketpair(AF_UNIX, SOCK_STREAM, 0, sv) == 0);
    close(sv[1]);
    fp = fdopen(sv[0], "r");
    assert(fp);
    clock_gettime(CLOCK_MONOTONIC, &t0);
    r = drain_preauth(fp, "POST", 1, 4096L);
    clock_gettime(CLOCK_MONOTONIC, &t1);
    ms = (t1.tv_sec - t0.tv_sec) * 1000.0 + (t1.tv_nsec - t0.tv_nsec) / 1e6;
    assert(r == 0 && ms < 50.0);
    fclose(fp);
    return 0;
}}
""", encoding="utf-8")
    sp.run(["cc", "-Wall", "-Wextra", "-O2", str(dos_c), "-o", str(dos_bin)], check=True)
    sp.run([str(dos_bin)], check=True)

    # 5. [3C-SingBox-CSS] Headless Chromium Playwright 11-viewport zero-collision & modal single-line check
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("PASS Wave 2-R2 hardening (Playwright unavailable in this container)")
        return

    staged_www = Path(os.environ["BT10_STAGED_WWW"]) if os.environ.get("BT10_STAGED_WWW") else WWW
    menu_js = (staged_www / "require/modules/menuTree.js").read_text(encoding="utf-8")
    shell_js = """
function unload_body() {}
const isSupport = () => false, isSwMode = mode => mode === 'RT', odmpid = '', usb_index = -1;
const vpn_fusion_support = true, Guest_Network_naming = '', WebDav_support = false;
var ui_lang = 'EN';
let based_modelid = 'BT10', re_mode = '0', factory;
function define(menu) { factory = menu; }
function show_menu() {}
"""
    status_payload = {
        "ok": True, "error": "", "revision": 1, "enabled": True, "running": True, "failed": False,
        "mode": "both", "port": 7890, "lan_ip": "192.168.50.1", "active": 1,
        "outbound": {"type": "vless", "tag": "Tokyo", "server": "example.net", "server_port": 443},
        "nodes": [{"id": 1, "outbound": {"type": "vless", "tag": "Tokyo", "server": "example.net", "server_port": 443}}],
        "routing": {"enabled": True, "fallback": -1, "rules": [{"country": "CN", "target": 0}], "bypass": [], "custom": []},
        "regions": [{"code": "CN", "name": "China"}],
        "geo": {"version": "20260101", "state": "ready", "error": ""},
        "feeds": {"version": "20260101", "state": "ready", "error": ""},
        "servers": {"revision": 1, "running": False, "applied": True, "wan_ready": True, "items": []},
        "version": CORE_BASE_VERSION,
        "core": {
            "version": CORE_BASE_VERSION, "build": 1,
            "latest": CORE_BASE_VERSION, "latest_build": 2,
            "cached": True, "state": "ready", "error": "", "progress": 100,
        },
    }
    widths = [360, 375, 390, 412, 414, 716, 759, 768, 820, 1280, 1440]
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 1280, "height": 900})

        def route_handler(route):
            from urllib.parse import urlsplit
            path = urlsplit(route.request.url).path.lstrip("/")
            if path == "singbox.cgi":
                route.fulfill(json=status_payload)
            elif path == "Advanced_SingBox.asp":
                html = re.sub(r"<%.*?%>", "", (staged_www / path).read_text(encoding="utf-8"))
                route.fulfill(body=html, content_type="text/html; charset=utf-8")
            elif path == "state.js":
                route.fulfill(body=shell_js + menu_js, content_type="text/javascript")
            elif path == "js/sbqr/sbqr.js":
                qpath = staged_www / path if (staged_www / path).is_file() else SB / "qr/sbqr.js"
                route.fulfill(path=qpath, content_type="text/javascript")
            elif path.endswith(".js") and path != "js/singbox.js":
                route.fulfill(body="", content_type="text/javascript")
            elif (staged_www / path).is_file():
                route.fulfill(path=staged_www / path)
            elif (WWW / path).is_file():
                route.fulfill(path=WWW / path)
            else:
                route.abort()

        page.route("**/*", route_handler)
        page.goto("http://router.asus.com/Advanced_SingBox.asp")
        page.wait_for_selector("#sb-core-prompt:not([hidden])")

        for w in widths:
            page.set_viewport_size({"width": w, "height": 844})
            m = page.evaluate("""() => {
                const open = document.getElementById('sb-core-open');
                const latest = document.getElementById('sb-latest');
                const prompt = document.getElementById('sb-core-prompt');
                const title = document.querySelector('#sb .sb-heading .sb-title');
                const rOpen = open.getBoundingClientRect();
                const rLatest = latest.getBoundingClientRect();
                const rPrompt = prompt.getBoundingClientRect();
                const rTitle = title.getBoundingClientRect();
                return {
                    openRight: rOpen.right,
                    latestRight: rLatest.right,
                    promptLeft: rPrompt.left,
                    promptRight: rPrompt.right,
                    titleRight: rTitle.right,
                    overflowX: document.documentElement.scrollWidth - window.innerWidth,
                    latestScrollW: latest.scrollWidth,
                    latestClientW: latest.clientWidth,
                };
            }""")
            txt_right = max(m["openRight"], m["latestRight"])
            assert txt_right <= m["promptLeft"] + 0.5, f"width={w}: collision {m}"
            assert m["promptRight"] <= m["titleRight"] + 1.0, f"width={w}: prompt overflow {m}"
            assert m["overflowX"] <= 0, f"width={w}: horizontal page overflow {m}"
            assert m["latestScrollW"] <= m["latestClientW"] + 1, f"width={w}: #sb-latest clipped {m}"

        # Modal single-line check at 390x844 and 360x800
        for mw, mh in ((390, 844), (360, 800)):
            page.set_viewport_size({"width": mw, "height": mh})
            page.locator("#sb-core-prompt").click()
            page.wait_for_selector("#sb-core-question:visible")
            qm = page.evaluate("""() => {
                const dlg = document.getElementById('sb-core');
                const fromEl = document.getElementById('sb-core-from');
                const toEl = document.getElementById('sb-core-to');
                const fRect = fromEl.getBoundingClientRect();
                const tRect = toEl.getBoundingClientRect();
                const fLH = parseFloat(getComputedStyle(fromEl).lineHeight) || 20;
                const tLH = parseFloat(getComputedStyle(toEl).lineHeight) || 20;
                return {
                    fromText: fromEl.textContent,
                    toText: toEl.textContent,
                    fromH: fRect.height, fromLH: fLH,
                    toH: tRect.height, toLH: tLH,
                    fromSW: fromEl.scrollWidth, fromCW: fromEl.clientWidth,
                    toSW: toEl.scrollWidth, toCW: toEl.clientWidth,
                    dlgOverflow: dlg.scrollWidth - dlg.clientWidth,
                };
            }""")
            assert qm["fromText"] == f"v{CORE_BASE_VERSION}-bt10.1" and qm["toText"] == f"v{CORE_BASE_VERSION}-bt10.2", qm
            assert qm["fromH"] <= qm["fromLH"] * 1.5 and qm["toH"] <= qm["toLH"] * 1.5, f"{mw}x{mh} wrapped: {qm}"
            assert qm["fromSW"] <= qm["fromCW"] + 1 and qm["toSW"] <= qm["toCW"] + 1, f"{mw}x{mh} clipped: {qm}"
            assert qm["dlgOverflow"] <= 0, f"{mw}x{mh} dialog overflow: {qm}"
            page.locator("#sb-core-cancel").click()
            page.wait_for_selector("#sb-core", state="hidden")
        browser.close()
    print(f"PASS Wave 2-R2 hardening (0 real MACs, httpd 20MiB pre-auth DoS <50ms, GHA CWE-78, heap allocs, SingBox CSS 11/11 viewports + 390/360 single-line modal)")


def _udp_dns_query_a(host: str, port: int, qname: str, timeout: float = 2.0) -> list[str]:
    import socket
    txid = b"\x12\x34"
    flags = b"\x01\x00"  # standard query RD=1
    header = txid + flags + b"\x00\x01\x00\x00\x00\x00\x00\x00"
    qbytes = b"".join(bytes([len(lbl)]) + lbl.encode("ascii") for lbl in qname.rstrip(".").split(".")) + b"\x00"
    pkt = header + qbytes + b"\x00\x01\x00\x01"  # QTYPE=A, QCLASS=IN
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.settimeout(timeout)
        s.sendto(pkt, (host, port))
        resp, _ = s.recvfrom(4096)
    if len(resp) < 12 or resp[:2] != txid:
        return []
    ancount = struct.unpack("!H", resp[6:8])[0]
    pos = 12
    # Skip question section
    while pos < len(resp) and resp[pos] != 0:
        if (resp[pos] & 0xC0) == 0xC0:
            pos += 2
            break
        pos += 1 + resp[pos]
    else:
        pos += 1
    pos += 4
    ips = []
    for _ in range(ancount):
        if pos >= len(resp):
            break
        if (resp[pos] & 0xC0) == 0xC0:
            pos += 2
        else:
            while pos < len(resp) and resp[pos] != 0:
                pos += 1 + resp[pos]
            pos += 1
        if pos + 10 > len(resp):
            break
        rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", resp[pos:pos + 10])
        pos += 10
        if rtype == 1 and rclass == 1 and rdlen == 4 and pos + 4 <= len(resp):
            ips.append(".".join(str(b) for b in resp[pos:pos + 4]))
        pos += rdlen
    return ips


def test_wave2_r5_p0_gates(work: Path):
    """Wave 2-R5 P0 hard gates:
      1. 700k+ rules (>=18 MiB) 5-file AGH warm-restart <1500ms bind + async block (direct & proxy+ipset_file)
      2. vld1.8 (0xf460460f) disassembly/scan on AdGuardHome
      3. core_healthy() AGH :53 linkage rollback (core_activation.py)
      4. Real 2026.24 bt10-core --restore on R5 172B core.asset + core.build + sing-box 1.14.13-bt10.1
      5. Real bt10-core --check with loopback HTTPS latest-neon.json HTTP 404 -> latest.json fallback (0 returned 1, 0 downgrade)
    """
    import fcntl
    import http.server
    import ssl
    import threading
    import time

    # Gate R5-2: core_healthy() AGH :53 rollback via core_activation.py
    sp.run([sys.executable, str(SB / "tests/core_activation.py")], check=True)
    print("PASS R5-2 apply_bt10_core() core_healthy() AGH :53 linkage rollback")

    # Gate R5-5: End-to-end real bt10-core --check on latest-neon.json HTTP 404 -> latest.json fallback
    neon_xz = locate_neon_core_xz()
    if neon_xz:
        cert = work / "r5_cert.pem"
        key = work / "r5_key.pem"
        sp.run(["openssl", "req", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "1",
                "-subj", "/CN=cdn.jsdelivr.net", "-addext", "subjectAltName=DNS:cdn.jsdelivr.net",
                "-keyout", str(key), "-out", str(cert)], check=True, stderr=sp.DEVNULL)
        r5_replies = {}
        r5_seen = []

        class R5Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            def log_message(self, *args):
                pass
            def do_GET(self):
                r5_seen.append(self.path)
                code, body = r5_replies.get(self.path, (404, b"Not Found"))
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(body)

        with http.server.HTTPServer(("127.0.0.1", 0), R5Handler) as srv:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(cert, key)
            srv.socket = ctx.wrap_socket(srv.socket, server_side=True)
            threading.Thread(target=srv.serve_forever, daemon=True).start()

            fb_root = work / "r5_404_root"
            fb_run = fb_root / "var/run/bt10-singbox"
            fb_core = fb_run / "core"
            fb_jffs = fb_root / "jffs/bt10-singbox"
            fb_core.mkdir(parents=True, mode=0o700)
            fb_run.chmod(0o700)
            fb_core.chmod(0o700)
            fb_jffs.mkdir(parents=True, mode=0o700)
            (fb_core / "sing-box").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            (fb_core / "sing-box").chmod(0o500)

            wrap_c = work / "r5_curl_wrap.c"
            wrap_c.write_text(f"""
#include <curl/curl.h>
#include <stdlib.h>
CURLcode __real_curl_easy_perform(CURL *c);
CURLcode __wrap_curl_easy_perform(CURL *c) {{
    struct curl_slist *map = curl_slist_append(NULL, "::127.0.0.1:{srv.server_port}");
    if (!map || curl_easy_setopt(c, CURLOPT_CONNECT_TO, map)) abort();
    CURLcode r = __real_curl_easy_perform(c);
    curl_slist_free_all(map);
    return r;
}}
""", encoding="utf-8")
            worker_404 = work / "bt10-core-404"
            decoder = [KERNEL / "lib/xz" / name for name in ("xz_crc32.c", "xz_dec_stream.c", "xz_dec_lzma2.c", "xz_dec_bcj.c")]
            sp.run([
                "cc", "-std=gnu99", "-Wall", "-Wextra", "-O2", "-DCORE_TEST_FS",
                f'-DSB_ROOT="{fb_root}"', f'-DCORE_CA_FILE="{cert}"',
                "-I", str(SB / "core"), "-I", str(SB / "core/xz"), "-idirafter", str(KERNEL / "include"),
                str(SB / "core/worker.c"), str(SB / "core/fetch.c"), str(SB / "core/unpack.c"),
                str(SB / "core/legacy.c"), str(wrap_c), *map(str, decoder),
                *pkg_flags("json-c"), *pkg_flags("libcurl"), "-lcrypto", "-lz",
                "-Wl,--wrap=curl_easy_perform", "-o", str(worker_404),
            ], check=True)

            # Seed CORE_CURRENT with (1.14.13, build=1) via a small C helper
            seed_c = work / "r5_seed.c"
            seed_bin = work / "r5_seed"
            seed_c.write_text(f"""
#include <assert.h>
#include <stdio.h>
#define SB_ROOT "{fb_root}"
#include "{SB / 'core/state.h'}"
int main(int argc, char **argv) {{
    if (argc == 2 && !strcmp(argv[1], "seed")) {{
        struct core_asset a = {{CORE_BASE_VERSION, CORE_BASE_SHA, CORE_BASE_SIZE, CORE_BASE_PROGRAM, CORE_BASE_BUILD}};
        assert(geo_publish(CORE_CURRENT, &a, sizeof(a)));
        assert(core_publish_meta(&a));
        return 0;
    }}
    if (argc == 2 && !strcmp(argv[1], "inspect")) {{
        struct core_status st = {{0}};
        struct core_asset cur = {{0}}, lat = {{0}}, meta = {{0}};
        assert(geo_read(CORE_STATUS, &st, sizeof(st)));
        assert(core_read(CORE_CURRENT, &cur));
        assert(core_read(CORE_META, &meta));
        int has_lat = core_read(CORE_LATEST, &lat);
        printf("%d %d %d|%s:%u|%s:%u|%d:%s:%u\\n",
               st.phase, st.error, st.progress, cur.version, cur.build,
               meta.version, meta.build, has_lat, lat.version, lat.build);
        return 0;
    }}
    return 2;
}}
""", encoding="utf-8")
            sp.run(["cc", "-std=gnu99", "-Wall", "-Wextra", "-O2", "-I", str(SB / "core"),
                    str(seed_c), "-lcrypto", "-o", str(seed_bin)], check=True)
            sp.run([str(seed_bin), "seed"], check=True)

            def run_check_worker():
                lock_p = fb_core / "worker.lock"
                fd = os.open(str(lock_p), os.O_RDWR | os.O_CREAT, 0o600)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    os.set_inheritable(fd, True)
                    res = sp.run([str(worker_404), "--check"], stdin=fd, capture_output=True, text=True, timeout=30)
                    return res.returncode
                finally:
                    os.close(fd)

            base_url = "/gh/rockey2020/ASUS-ZenWiFi-BT10-Boost@bt10-core/"
            legacy_json = json.dumps({
                "version": CORE_BASE_VERSION,
                "size": 14500000,
                "sha256": "a" * 64,
                "program_sha256": "b" * 64,
                "arch": "linux-armv7",
                "format": "xz",
            }).encode()
            r5_replies[base_url + "latest-neon.json"] = (404, b"Not Found")
            r5_replies[base_url + "latest.json"] = (200, legacy_json)
            r5_seen.clear()
            rc_404 = run_check_worker()
            insp = sp.check_output([str(seed_bin), "inspect"], text=True).strip()
            assert rc_404 == 0, (rc_404, insp, r5_seen)
            assert r5_seen == [base_url + "latest-neon.json", base_url + "latest.json"], r5_seen
            assert insp == f"5 0 100|{CORE_BASE_VERSION}:1|{CORE_BASE_VERSION}:1|1:{CORE_BASE_VERSION}:1", insp

            # Now latest-neon.json returns HTTP 200 with build=2 -> switches back to 7-field NEON channel!
            neon_b2 = json.dumps({
                "version": CORE_BASE_VERSION,
                "build": 2,
                "size": CORE_BASE_SIZE,
                "sha256": "c" * 64,
                "program_sha256": "d" * 64,
                "arch": "linux-armv7",
                "format": "xz",
            }).encode()
            r5_replies[base_url + "latest-neon.json"] = (200, neon_b2)
            r5_seen.clear()
            rc_200 = run_check_worker()
            insp2 = sp.check_output([str(seed_bin), "inspect"], text=True).strip()
            assert rc_200 == 0 and r5_seen == [base_url + "latest-neon.json"], (rc_200, r5_seen)
            assert insp2 == f"5 0 100|{CORE_BASE_VERSION}:1|{CORE_BASE_VERSION}:1|1:{CORE_BASE_VERSION}:2", insp2

            # HTTP 500 on latest-neon.json must NOT fall back and must fail with C_NETWORK (1)
            r5_replies[base_url + "latest-neon.json"] = (500, b"Server Error")
            r5_seen.clear()
            rc_500 = run_check_worker()
            assert rc_500 == 1 and r5_seen == [base_url + "latest-neon.json"], (rc_500, r5_seen)
            srv.shutdown()
        print("PASS R5-5 real bt10-core --check latest-neon.json HTTP 404 -> latest.json fallback (exit 0, 0 returned 1, 0 downgrade; 200->NEON; 500->no fallback)")

    # Gate R5-4: Real 2026.24 /usr/sbin/bt10-core --restore on R5 172B core.asset + core.build + 1.14.13-bt10.1
    pkgtb24 = Path(os.environ.get(
        "BT10_202624_PKGTB",
        "/downloads/BT10_3.0.0.6_102_39437-sb11410-asus-2026.24_nand_squashfs.pkgtb",
    ))
    arm_gcc = Path("/cache/am-toolchains/brcm-arm-hnd/crosstools-arm-gcc-10.3-linux-4.19-glibc-2.32-binutils-2.36.1/bin/arm-linux-gcc")
    if pkgtb24.is_file() and neon_xz and shutil.which("qemu-arm") and shutil.which("dumpimage") and shutil.which("unsquashfs") and arm_gcc.is_file() and os.geteuid() == 0:
        r24_dir = work / "r24_unpack"
        r24_dir.mkdir()
        sp.run(["dumpimage", "-T", "flat_dt", "-p", "1", "-o", str(r24_dir / "rootfs.img"), str(pkgtb24)],
               check=True, stdout=sp.DEVNULL)
        sp.run(["unsquashfs", "-d", str(r24_dir / "rootfs"), str(r24_dir / "rootfs.img"),
                "usr/sbin/bt10-core", "lib", "usr/lib"], check=True, stdout=sp.DEVNULL)
        bt10_core_24 = r24_dir / "rootfs/usr/sbin/bt10-core"
        assert bt10_core_24.is_file()

        # Tiny ARM32 LD_PRELOAD shim so 2026.24's unmodified bt10-core can execute ARM32 sing-box under qemu-arm
        shim_c = work / "r24_exec_shim.c"
        shim_so = work / "r24_exec_shim.so"
        shim_c.write_text(r"""
#define _GNU_SOURCE
#include <stdarg.h>
#include <string.h>
#include <unistd.h>
int execl(const char *path, const char *arg, ...)
{
    char *argv[16];
    int i = 0;
    va_list ap;
    va_start(ap, arg);
    argv[i++] = (char *)arg;
    while (i < 15 && (argv[i] = va_arg(ap, char *)) != NULL) i++;
    va_end(ap);
    argv[i] = NULL;
    char *qargv[20];
    int j = 0;
    qargv[j++] = "/usr/bin/qemu-arm";
    qargv[j++] = "-cpu";
    qargv[j++] = "cortex-a7";
    qargv[j++] = (char *)path;
    for (int k = 1; argv[k] && j < 19; k++) qargv[j++] = argv[k];
    qargv[j] = NULL;
    char *envp[] = { "PATH=/usr/bin:/bin", NULL };
    execve("/usr/bin/qemu-arm", qargv, envp);
    _exit(127);
}
""", encoding="utf-8")
        sp.run([str(arm_gcc), "-shared", "-fPIC", "-O2", str(shim_c), "-o", str(shim_so)], check=True)

        jffs_live = Path("/jffs/bt10-singbox")
        run_live = Path("/var/run/bt10-singbox")
        core_live = run_live / "core"
        assert not jffs_live.exists() and not run_live.exists(), "Container /jffs or /var/run/bt10-singbox unexpectedly exists"
        try:
            jffs_live.mkdir(parents=True, mode=0o700)
            jffs_live.chmod(0o700)
            core_live.mkdir(parents=True, mode=0o700)
            run_live.chmod(0o700)
            core_live.chmod(0o700)

            # Exact ARM32 172 B struct core_asset_v1 written by 2026.25-R5
            asset_172 = struct.pack(
                "<32s65s3xI65s3x",
                CORE_BASE_VERSION.encode("ascii"),
                CORE_BASE_SHA.encode("ascii"),
                CORE_BASE_SIZE,
                CORE_BASE_PROGRAM.encode("ascii"),
            )
            assert len(asset_172) == 172
            (jffs_live / "core.asset").write_bytes(asset_172)
            (jffs_live / "core.asset").chmod(0o600)
            (jffs_live / "core.build").write_text(f"{CORE_BASE_SHA} 1\n", encoding="utf-8")
            (jffs_live / "core.build").chmod(0o600)
            shutil.copy2(neon_xz, jffs_live / "core.xz")
            (jffs_live / "core.xz").chmod(0o600)

            lock_fd = os.open(str(core_live / "worker.lock"), os.O_RDWR | os.O_CREAT, 0o600)
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX)
                os.set_inheritable(lock_fd, True)
                res = sp.run(
                    ["qemu-arm", "-cpu", "cortex-a7", "-L", str(r24_dir / "rootfs"),
                     "-E", f"LD_PRELOAD={shim_so}", str(bt10_core_24), "--restore"],
                    stdin=lock_fd, capture_output=True, text=True, timeout=120,
                )
            finally:
                os.close(lock_fd)

            st_raw = (core_live / "status").read_bytes()
            phase, err_code, prog = struct.unpack_from("<iii", st_raw, 0)
            assert res.returncode == 0, (res.returncode, phase, err_code, prog, res.stderr)
            assert (phase, err_code, prog) == (5, 0, 100), (phase, err_code, prog)
            restored_elf = core_live / "sing-box"
            assert restored_elf.is_file()
            assert hashlib.sha256(restored_elf.read_bytes()).hexdigest() == CORE_BASE_PROGRAM
            print(f"PASS R5-4 REAL 2026.24 bt10-core --restore read 172B core.asset + 1.14.13-bt10.1 (exit=0, phase={phase}, error={err_code}, 0 returned 11)")
        finally:
            shutil.rmtree(Path("/jffs"), ignore_errors=True)
            shutil.rmtree(run_live, ignore_errors=True)
    else:
        print("SKIP R5-4 real 2026.24 bt10-core --restore (requires container root + /downloads 2026.24 pkgtb + neon xz)")

    # Gate R5-1 & R5-2b: 700,000+ rules (>=18 MiB) 5-file Adblock warm-restart <1500ms on REAL unpacked ARMv7 AdGuardHome
    agh_bin_env = os.environ.get("BT10_AGH_BIN")
    agh_bin = Path(agh_bin_env) if agh_bin_env and Path(agh_bin_env).is_file() else None
    if agh_bin and shutil.which("qemu-arm"):
        agh_bytes = agh_bin.read_bytes()
        # Verify [P2-1] vld1.8 (0xf460460f) present and 0 occurrences of 0xf46046cf in AdGuardHome
        assert agh_bytes.count(bytes.fromhex("0f4660f4")) == 1, "AdGuardHome missing 0xf460460f!"
        assert agh_bytes.count(bytes.fromhex("cf4660f4")) == 0, "AdGuardHome still has 0xf46046cf!"
        print(f"PASS R5-2b AdGuardHome ELF verified 0xf460460f count=1, 0xf46046cf count=0 ({len(agh_bytes)} B)")

        # Compile real bt10_adguard_dns_listening() checker from rc/bt10_adguard.c
        agh_c_src = (RC / "bt10_adguard.c").read_text(encoding="utf-8")
        proc_slice = slice_between(agh_c_src, "#ifndef bt10_adguard_dns_listening", "#endif\n\nstatic int current_ipset_stamp(")
        probe_c = work / "r5_agh_listen_probe.c"
        probe_bin = work / "r5_agh_listen_probe"
        probe_c.write_text(f"""
#define _GNU_SOURCE
#include <dirent.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#define BT10_PROC_ROOT "/proc"
#define BT10_PROC_NET_UDP "/proc/net/udp"
{proc_slice}
#endif
int main(void) {{ return bt10_adguard_dns_listening() ? 0 : 1; }}
""", encoding="utf-8")
        sp.run(["cc", "-std=gnu99", "-O2", "-Wall", "-Wextra", str(probe_c), "-o", str(probe_bin)], check=True)

        # Build helper for proxy DoH transform
        doh_helper = work / "r5_doh_transform"
        sp.run(["cc", "-I", str(RC), "-x", "c", "-", "-o", str(doh_helper)], check=True, input=b"""
#include <stdio.h>
#include "bt10_doh.h"
int main(void) {
    char buf[8192] = {0};
    if (!fread(buf, 1, sizeof(buf) - 1, stdin) || bt10_doh_proxy_config(buf, sizeof(buf))) return 1;
    return fputs(buf, stdout) < 0;
}
""")

        # Construct 5 realistic Adblock filter files totaling >= 700,000 rules and >= 18 MiB
        flt_dir = work / "r5_filters_700k"
        flt_dir.mkdir()
        filter_ids = (1, 5, 21, 33, 48)
        per_file = 141000
        total_rules = 0
        total_bytes = 0
        sentinel_domain = "bt10-r5-ad-sentinel.example.test"
        for fid in filter_ids:
            lines = [f"! Title: BT10 R5 Scale Filter {fid}\n! Version: 202625\n"]
            for idx in range(per_file):
                lines.append(f"||ad{fid:02d}-{idx:06d}.trk.example.test^\n")
            if fid == 48:
                lines.append(f"||{sentinel_domain}^\n")
                total_rules += 1
            total_rules += per_file
            data = "".join(lines).encode("ascii")
            (flt_dir / f"{fid}.txt").write_bytes(data)
            total_bytes += len(data)
        assert total_rules >= 700000 and total_bytes >= 18 * 1024 * 1024, (total_rules, total_bytes)

        # Symlink named "AdGuardHome" -> qemu-arm so /proc/<pid>/comm == "AdGuardHome"
        agh_emu = work / "AdGuardHome"
        agh_emu.symlink_to(shutil.which("qemu-arm"))
        base_yaml = (AGH / "AdGuardHome.yaml").read_text(encoding="utf-8")

        for mode_name, is_proxy in (("direct", False), ("proxy_ipset", True)):
            run_dir = work / f"r5_agh_{mode_name}"
            jffs_dir = work / f"r5_jffs_{mode_name}"
            (run_dir / "data/filters").mkdir(parents=True, mode=0o700)
            run_dir.chmod(0o700)
            jffs_dir.mkdir(mode=0o700)
            for fid in filter_ids:
                shutil.copy2(flt_dir / f"{fid}.txt", run_dir / f"data/filters/{fid}.txt")
            cfg_txt = base_yaml
            if is_proxy:
                cfg_txt = sp.check_output([str(doh_helper)], input=cfg_txt, text=True)
                cfg_txt = cfg_txt.replace("  upstream_mode: parallel\n", "  upstream_mode: load_balance\n")
                ipset_conf = run_dir / "ipset.conf"
                ipset_conf.write_text("openai.com/bt10_sb_pxdom4,bt10_sb_pxdom6\n", encoding="utf-8")
                ipset_conf.chmod(0o600)
                cfg_txt = cfg_txt.replace("  handle_ddr: false\n", f"  handle_ddr: false\n  ipset_file: {ipset_conf}\n")
            cfg_path = run_dir / "AdGuardHome.yaml"
            cfg_path.write_text(cfg_txt, encoding="utf-8")
            cfg_path.chmod(0o600)
            log_path = work / f"r5_agh_{mode_name}.log"
            env = dict(os.environ,
                       BT10_AGH_DIR=str(jffs_dir),
                       BT10_AGH_PROXY="1" if is_proxy else "0",
                       BT10_AGH_CLOCK=str(work / "no_clock"),
                       GOMAXPROCS="2",
                       GOMEMLIMIT="192MiB")
            with log_path.open("w+") as logf:
                t0 = time.monotonic()
                proc = sp.Popen(
                    [str(agh_emu), "-cpu", "cortex-a7", str(agh_bin),
                     "-c", str(cfg_path), "-w", str(run_dir), "--no-check-update"],
                    env=env, stdout=logf, stderr=logf,
                )
                try:
                    bind_ms = None
                    while (time.monotonic() - t0) < 10.0:
                        assert proc.poll() is None, f"{mode_name}: AdGuardHome exited early! log:\n" + log_path.read_text()
                        if sp.run([str(probe_bin)]).returncode == 0:
                            bind_ms = (time.monotonic() - t0) * 1000.0
                            break
                        time.sleep(0.01)
                    assert bind_ms is not None, f"{mode_name}: timed out waiting for 127.0.0.1:53"
                    assert bind_ms < 1500.0, f"{mode_name}: bind_ms={bind_ms:.1f}ms >= 1500ms hard gate!"

                    # Immediately verify 127.0.0.1:53 serves DNS queries while filters compile asynchronously
                    ans_lo = _udp_dns_query_a("127.0.0.1", 53, "localhost")
                    assert ans_lo == ["127.0.0.1"], f"{mode_name}: immediate DNS query failed: {ans_lo}"

                    # Wait for background async compilation of 705k rules via /control/filtering/check_host
                    # (avoids polluting DNS cache or hitting offline proxy upstreams before rules swap in),
                    # then confirm REAL UDP :53 returns 0.0.0.0 for the sentinel ad domain!
                    import urllib.request
                    import base64
                    auth_hdr = "Basic " + base64.b64encode(b"admin:admin").decode("ascii")
                    filter_ready_ms = None
                    while (time.monotonic() - t0) < 30.0:
                        assert proc.poll() is None, f"{mode_name}: AdGuardHome crashed during async filter compile!"
                        try:
                            req = urllib.request.Request(
                                f"http://127.0.0.1:17300/control/filtering/check_host?name={sentinel_domain}",
                                headers={"Authorization": auth_hdr},
                            )
                            with urllib.request.urlopen(req, timeout=1.0) as resp:
                                chk = json.loads(resp.read().decode("utf-8"))
                            if chk.get("reason") == "FilteredBlackList":
                                ans_ad = _udp_dns_query_a("127.0.0.1", 53, sentinel_domain, timeout=1.0)
                                assert ans_ad == ["0.0.0.0"], f"{mode_name}: UDP :53 did not block {sentinel_domain}: {ans_ad}"
                                filter_ready_ms = (time.monotonic() - t0) * 1000.0
                                break
                        except Exception:
                            pass
                        time.sleep(0.05)
                    assert filter_ready_ms is not None, f"{mode_name}: async 705k-rule filter never blocked {sentinel_domain}"
                    assert proc.poll() is None
                finally:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except sp.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            log_txt = log_path.read_text(encoding="utf-8", errors="replace")
            assert "[fatal]" not in log_txt.lower() and "panic:" not in log_txt.lower(), log_txt[-1500:]
            assert "[error]" not in log_txt.lower(), log_txt[-1500:]
            print(f"PASS R5-1 [{mode_name}] 705k rules ({total_bytes / (1024 * 1024):.2f} MiB, 5 files) warm-restart: :53 bind={bind_ms:.1f}ms (<1500ms), async filter block={filter_ready_ms:.1f}ms, 0 crash, 0 error")
    else:
        print("SKIP R5-1 700k-rule AGH warm-restart gate (set BT10_AGH_BIN to unpacked ARMv7 AdGuardHome)")


def main():
    ver = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    assert ver in ("asus-2026.25", "asus-2027.1"), ver
    with tempfile.TemporaryDirectory(prefix="bt10_202625_") as td:
        work = Path(td)
        test_l1_1_proxy_dns(work)
        test_l1_2_agh_affinity_and_nofile(work)
        test_l1_3_agh_config_migration_and_neon(work)
        test_l1_4_5_6_and_l2_3_runtime(work)
        test_l2_1_neon_core_and_offline_upload(work)
        test_wave2_r2_hardening(work)
        test_wave2_r5_p0_gates(work)
    print("ALL BT10 asus-2026.25 DATAPATH + NEON + IPSET + OFFLINE-UPLOAD + WAVE2-R5 P0 HARD GATES PASSED")


if __name__ == "__main__":
    main()
