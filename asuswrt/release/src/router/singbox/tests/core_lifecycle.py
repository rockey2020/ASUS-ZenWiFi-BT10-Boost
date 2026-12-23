#!/usr/bin/env python3
"""Exercise core CGI, watchdog scheduling and the real worker in a private tree.

Only HTTPS, archive extraction and PID 1 are fixtures. Run core_fetch.py,
core_unpack.py and core_activation.py for the corresponding component tests.
"""
import fcntl
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess as sp
import tempfile
import time

HERE = Path(__file__).resolve().parent
SRC = HERE.parent
CORE = SRC / "core"
BASE = "1.14.11"
NEXT = "1.14.12"

STUB = r'''
#include "state.h"
#include "unpack.h"
#include <sys/statvfs.h>

int __real_rename(const char *, const char *);
int __wrap_rename(const char *src, const char *dest)
{
    if (getenv("CUT") && !strcmp(dest,getenv("CUT"))) _exit(80);
    return __real_rename(src,dest);
}
int __real_statvfs(const char *, struct statvfs *);
int __wrap_statvfs(const char *path, struct statvfs *s)
{
    if (__real_statvfs(path,s)) return -1;
    if (getenv("FREE_MIB"))
        s->f_bavail=atoi(getenv("FREE_MIB"))*1024UL*1024/s->f_frsize;
    return 0;
}

int core_latest(struct core_asset *a)
{
    FILE *fp=fopen(SB_ROOT "/checks","a");
    if (!fp) return -1;
    fputs("check\n",fp);
    fclose(fp);
    if (getenv("METADATA_FAIL")) return -1;
    const char *v=getenv("LATEST");
    snprintf(a->version,sizeof(a->version),"%s",v ? v : "1.14.12");
    a->size=CORE_BASE_SIZE;
    if (!strcmp(a->version,SB_VERSION)) strcpy(a->digest,CORE_BASE_SHA);
    else memset(a->digest,'a',64);
    strcpy(a->program,CORE_BASE_PROGRAM);
    if (getenv("CHANGED")) a->digest[0]='b';
    if (getenv("CHANGED_PROGRAM")) a->program[0]='b';
    return 0;
}

static int fetch(const struct core_asset *a, int fd, void (*progress)(int), int bootstrap)
{
    FILE *fp=fopen(SB_ROOT "/events","a");
    if (!fp) return -1;
    fprintf(fp,"%s %s\n",bootstrap ? "static" : "normal",a->version);
    fclose(fp);
    progress(25);
    while (!access(SB_ROOT "/stall",F_OK)) usleep(10000);
    if (write(fd,a->digest,64)!=64 || getenv("INTERRUPT")) return -1;
    if (getenv("BAD_DOWNLOAD")) return -2;
    if (ftruncate(fd,a->size)) return -1;
    progress(100);
    return 0;
}

int core_fetch(const struct core_asset *a, int fd, void (*progress)(int))
{
    return fetch(a,fd,progress,0);
}

int core_bootstrap(const struct core_asset *a, int fd, void (*progress)(int))
{
    return fetch(a,fd,progress,1);
}

int core_unpack(const char *archive, const char *dest, const struct core_asset *a)
{
    char hash[64];
    int in=open(archive,O_RDONLY);
    if (in<0) return -1;
    int ok=read(in,hash,sizeof(hash))==sizeof(hash) && !memcmp(hash,a->digest,64);
    close(in);
    if (!ok || getenv("BAD_ARCHIVE")) return -2;
    FILE *f=fopen(dest,"wx");
    if (!f) return -1;
    fprintf(f,"#!/bin/sh\n"
              "case \"$1\" in\n"
              "version) echo 'sing-box version %s'\n"
              "echo 'Environment: go1 linux/arm'\n"
              "echo 'Tags: with_quic with_utls' ;;\n"
              "check) test \"$2\" = '-c' && test -r \"$3\" && ! grep -qx reject \"$3\" ;;\n"
              "*) exit 2 ;;\n"
              "esac\n",getenv("WRONG_VERSION") ? "0.0.0" : a->version);
    return fclose(f) || chmod(dest,0500) ? -1 : 0;
}

int __wrap_core_unpack_r16(const char *archive, const char *dest, const struct core_asset *a)
{
    return core_unpack(archive,dest,a);
}
'''

CLI = r'''
#define main api_main
#include "config.c"
#undef main
time_t __real_time(time_t *);
time_t __wrap_time(time_t *out)
{
    time_t now=getenv("TEST_NOW") ? (time_t)atoll(getenv("TEST_NOW")) : __real_time(NULL);
    if (out) *out=now;
    return now;
}
int main(int argc, char **argv)
{
    if (argc==2 && (!strcmp(argv[1],"cold") || !strcmp(argv[1],"online"))) {
        sb_core_schedule(!strcmp(argv[1],"online"));
        return 0;
    }
    return api_main(argc,argv);
}
'''


def exercise(root):
    worker, cli = root / "worker", root / "cli"
    (root / "var/run").mkdir(parents=True)
    (root / "jffs").mkdir()
    (root / "fake.c").write_text(STUB)
    (root / "entry.c").write_text(CLI)
    flags = ["cc", "-std=gnu99", "-Wall", "-Wextra", "-Werror", "-O2",
             f'-DSB_ROOT="{root}"', f'-DCORE_WORKER="{worker}"']
    sdk = os.getenv("JSON_C_FLAGS") or sp.check_output(
        ["pkg-config", "--cflags", "--libs", "json-c"], text=True)
    sp.run([*flags, "-DCORE_TEST_FS", "-I", CORE, CORE / "worker.c", root / "fake.c",
            CORE / "legacy.c", "-lcrypto", "-lz", "-Wl,--wrap=core_unpack_r16",
            "-Wl,--wrap=rename", "-Wl,--wrap=statvfs", "-o", worker], check=True)
    sp.run([*flags, "-I", HERE, root / "entry.c", SRC / "config.c", *shlex.split(sdk),
            "-lssl", "-lcrypto", "-Wl,--wrap=time", "-o", cli], check=True)
    run = root / "var/run/bt10-singbox"
    core = run / "core"
    disk = root / "jffs/bt10-singbox"
    archive, binary = disk / "core.xz", core / "sing-box"
    events, stall = root / "events", root / "stall"

    def call(body, **env):
        return sp.check_output([cli, body], text=True, env=dict(os.environ, **env))

    def request(action=None, ok=True, env=None, expected_notify=0, **fields):
        body = json.dumps(dict(action=action, **fields)) if action else "get"
        notify, raw = call(body, **(env or {})).split("\n", 1)
        reply = json.loads(raw)
        assert int(notify) == expected_notify and reply["ok"] is ok, (body, reply)
        return reply

    def done(version, state="ready", error="", trial=None):
        deadline = time.monotonic()+15
        while time.monotonic() < deadline:
            if (core / "activate").exists():
                assert trial in ("accept", "reject"), "unexpected activation"
                with (core / "apply.lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    if trial == "accept":
                        (core / "candidate").replace(binary)
                        shutil.copyfile(core / "activate", core / "current")
                    (core / "activate").rename(core / ("accepted" if trial == "accept" else "rejected"))
                trial = None
            info = request()["core"]
            if info["state"] not in ("checking", "applying", "downloading"):
                assert (info["version"], info["state"], info["error"]) == (version, state, error), info
                assert trial is None
                # A worker may have published the final result but still
                # hold the inherited flock until it actually exits.
                with (core / "worker.lock").open("r") as lock:
                    try:
                        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        time.sleep(.01)
                        continue
                return info
            time.sleep(.02)
        raise AssertionError(info)

    assert request()["core"]["state"] == "missing"
    request("core_install", ok=False, url="http://example.invalid")
    request("core_check", ok=False)
    request("core_upgrade", ok=False, version=NEXT)
    call("cold")
    done("", "waiting", "clock")
    assert not events.exists()
    for target in (core / "current", binary):
        call("online", CUT=str(target))
        done("", "failed", "interrupted")
        assert not binary.exists()
        (core / "status").unlink()  # expire watchdog cooldown
    events.unlink()
    print("PASS interrupted metadata and executable publication allow automatic retry")
    stall.touch()
    try:
        call("online")
        limit = time.monotonic()+5
        while request()["core"]["progress"] != 25:
            assert time.monotonic() < limit
            time.sleep(.01)
        request("core_install", ok=False)
        call("online")
    finally:
        stall.unlink()
    assert done(BASE)["cached"]
    assert events.read_text().splitlines() == ["normal " + BASE]
    first = binary.read_bytes()
    stamp = archive.stat().st_mtime_ns
    shutil.rmtree(run)
    call("cold", INTERRUPT="1")
    assert done(BASE)["cached"] and binary.read_bytes() == first
    assert len(events.read_text().splitlines()) == 1 and archive.stat().st_mtime_ns == stamp
    print("PASS cold boot, first online install, single worker, no offline redownload or rewrite")

    # No profile, no browser and no running proxy. Cold restore is offline.
    checks = root / "checks"
    call("cold")
    call("online", TEST_NOW="60")
    assert not done(BASE)["latest"] and not checks.exists()
    with (core / "worker.lock").open("r") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        call("online")
        assert not checks.exists()
    call("online")
    assert done(BASE)["latest"] == NEXT
    checked = int((core / "latest").stat().st_mtime)
    call("online", TEST_NOW=str(checked+86399), LATEST=BASE)
    call("cold", TEST_NOW=str(checked+86400), LATEST=BASE)
    assert done(BASE)["latest"] == NEXT and len(checks.read_text().splitlines()) == 1
    call("online", TEST_NOW=str(checked+86400), METADATA_FAIL="1")
    assert done(BASE, "failed", "network")["latest"] == NEXT
    # Neither network failure nor an early retry destroys the verified offer.
    failed = int((core / "status").stat().st_mtime)
    os.utime(core / "latest", (failed-90000, failed-90000))
    call("online", TEST_NOW=str(failed+3500))
    assert done(BASE, "failed", "network")["latest"] == NEXT
    assert len(checks.read_text().splitlines()) == 2
    call("online", TEST_NOW=str(failed+3601), LATEST=BASE)
    assert done(BASE)["latest"] == BASE and len(checks.read_text().splitlines()) == 3
    assert events.read_text().splitlines() == ["normal " + BASE]
    assert binary.read_bytes() == first and archive.stat().st_mtime_ns == stamp
    print("PASS daily metadata only, NTP and worker guards, hourly failure retry, no automatic upgrade")

    request("core_upgrade", ok=False, version=NEXT)
    # A delayed service event from an interrupted worker must not be
    # interpreted as an authorized trial when the next job takes the lock.
    shutil.copyfile(core / "current", core / "activate")
    request("core_check", env={"LATEST": "1.13.99"})
    assert not (core / "activate").exists()
    done(BASE, "failed", "verify")
    request("core_check", env={"METADATA_FAIL": "1"})
    done(BASE, "failed", "network")
    request("core_check")
    assert done(BASE)["latest"] == NEXT
    request("core_upgrade", ok=False, version=BASE)
    request("core_upgrade", ok=False, version="1.15.0")
    request("core_upgrade", ok=False, version=NEXT, digest="a"*64)
    for env in ({"LATEST": "1.14.13"}, {"CHANGED": "1"}, {"CHANGED_PROGRAM": "1"}):
        request("core_upgrade", version=NEXT, env=env)
        assert not done(BASE, "failed", "verify")["latest"]
        request("core_upgrade", ok=False, version=NEXT)
        request("core_check")
        done(BASE)
    assert events.read_text().splitlines() == ["normal " + BASE]
    print("PASS only approved official asset accepted, downgrade and stale version/digest rejected")

    def upgrade(**env):
        request("core_upgrade", version=NEXT, env=env)

    for mode, reason in [("INTERRUPT", "network"), ("BAD_DOWNLOAD", "verify"),
                         ("BAD_ARCHIVE", "verify"), ("WRONG_VERSION", "check")]:
        upgrade(**{mode: "1"})
        done(BASE, "failed", reason)
        assert not (core / "download").exists() and not (core / "candidate").exists()
    client, server = run / "config.json", run / "server/config.json"
    server.parent.mkdir(exist_ok=True)
    for config in (client, server):
        config.write_text("reject")
        upgrade()
        done(BASE, "failed", "check")
        config.write_text("{}")
    upgrade()
    done(BASE, "failed", "rollback", trial="reject")
    assert binary.read_bytes() == first and archive.stat().st_mtime_ns == stamp
    print("PASS interrupted fetch, invalid package, config incompatibility and trial failure retained old core")

    upgrade(FREE_MIB="10")
    assert done(NEXT, trial="accept")["cached"]
    assert binary.read_bytes() != first
    assert all(f.read_text() == "{}" for f in (client, server))
    second = binary.read_bytes()
    shutil.rmtree(run)
    call("cold")
    assert done(NEXT)["cached"] and binary.read_bytes() == second
    print("PASS manual upgrade, low-space single archive replacement, offline restart on upgraded version")

    request("save", enabled=True, mode="both", port=7890, expected_notify=1,
            outbound=dict(type="vless", uuid="e90dfacb-84ff-4369-8c96-a22cb4bda7ed", server="203.0.113.2", server_port=1080))
    profile = disk / "profile.json"
    saved = profile.read_bytes()
    with archive.open("r+b") as f:
        f.write(b"BAD")
    shutil.rmtree(run)
    call("cold")
    done("", "waiting", "clock")
    assert not binary.exists()
    call("online", FREE_MIB="0")
    assert not done(NEXT, "ready", "cache")["cached"]
    assert events.read_text().splitlines()[-1] == "static " + NEXT
    assert profile.read_bytes() == saved and call("dns_mode").strip() == "1"
    request("core_install")
    assert done(NEXT)["cached"]
    shutil.rmtree(run)
    call("cold", INTERRUPT="1")
    assert done(NEXT)["cached"] and binary.read_bytes() == second
    assert profile.read_bytes() == saved
    print("PASS missing core with enabled profile uses DNS-independent bootstrap and preserves policy")
    print("PASS corrupted cache rejected, RAM mode with insufficient JFFS, explicit cache retry")

    # Recreate both native metadata layouts from 1.14.10 firmware. The
    # extraction fixture reads the expected archive digest from its first 64 bytes.
    meta, tar = disk / "core.asset", disk / "core.tar.gz"

    def old_cache(path, bad_program=False):
        shutil.rmtree(run)
        archive.unlink()
        events.unlink()
        if path == tar:
            size = 23966696
            digest = b"5f33cc0f630952d4440ab578e52155c58db344dfaaae1375c91af99ae8f40f4f"
            meta.write_bytes(struct.pack("@32s65sL", b"1.14.10", digest, size))
        else:
            size = 14543980
            digest = b"6987de7ebdf2335cd495ab0cab81695978e94297f3719a112f7beecf40562d6d"
            program = b"661a57d858cfd91d46ab56d03ff9454e1d42fea0706697fd217fbbc80c0d6165"
            meta.write_bytes(struct.pack("@32s65sL65s0L", b"1.14.10", digest, size,
                                         b"0"*64 if bad_program else program))
        with path.open("wb") as stream:
            stream.write(digest)
            stream.truncate(size)
        path.chmod(0o600)

    for path in (tar, archive):
        old_cache(path)
        call("cold")
        assert done("1.14.10")["cached"] and not events.exists()
        call("online", LATEST=BASE)
        assert done("1.14.10")["latest"] == BASE and not events.exists()
        request("core_upgrade", version=BASE, env={"LATEST": BASE, "FREE_MIB": "10"})
        assert done(BASE, trial="accept")["cached"] and archive.exists() and not tar.exists()
        assert events.read_text().splitlines() == ["normal " + BASE]
    print("PASS offline 1.14.10 tar.gz and XZ restore, confirmed upgrade to pinned release")

    old_cache(archive, bad_program=True)
    call("cold")
    done("", "waiting", "clock")
    assert not binary.exists()
    call("online")
    assert done(BASE)["cached"] and events.read_text().splitlines() == ["static " + BASE]
    print("PASS altered legacy program digest rejected, bootstrap uses new pin")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))
