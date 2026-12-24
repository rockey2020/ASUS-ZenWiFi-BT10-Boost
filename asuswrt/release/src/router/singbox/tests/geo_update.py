#!/usr/bin/env python3
"""Replay a pinned CSV with a fake clock and download. Everything after
download (including the real sing-box check, fork/exec, files, locks, masked
API, daily gate and generated config) runs unchanged in an isolated tree.

python3 -B geo_update.py /path/to/sing-box CSV.gz
"""
import calendar
import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import struct
import subprocess as sp
import sys
import tempfile
import time
import zlib

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
GEO = SOURCE / "geo"
SNAPSHOT = json.loads((GEO/"snapshot.json").read_text())
STORE = (GEO/"store.h").read_text()
BUILTIN = int(re.search(r"^#define FEEDS_BUILTIN (\d+)", STORE, re.M)[1])
BASE = datetime.date.fromisoformat(SNAPSHOT["month"] + "-01")
assert re.search(r"^#define GEO_BUILTIN (\d+)", STORE, re.M)[1] == BASE.strftime("%Y%m")


def month(offset):
    years, index = divmod(BASE.month - 1 + offset, 12)
    return BASE.replace(year=BASE.year + years, month=index + 1)


NEXT = month(1).strftime("%Y-%m")
AFTER = month(2).strftime("%Y-%m")
BOX, ARCHIVE = [Path(s).resolve(strict=True) for s in sys.argv[1:]]

CLOCK = r'''
#include <stdlib.h>
#include <time.h>
time_t __wrap_time(time_t *p) {
    time_t t=(time_t)atol(getenv("WHEN"));
    if (p) *p=t;
    return t;
}
'''
FETCH = r'''
#include <unistd.h>
#include <stdio.h>
#include <string.h>
#include "fetch.h"
#include "feeds.h"
int feeds_fetch(const char *stage, const char *active, int current, int *next) {
    (void)active;
    const char *revision=getenv("UNCHANGED_REVISION");
    if (revision) {
        *next=atoi(revision);
        return *next<current ? -2 : 1;
    }
    *next=current+1;
    const char *names[]={"dw-proxy","dw-cn","dw-cnip","ls-cn",NULL};
    if (!access(SB_ROOT "/interrupt",F_OK)) _exit(42);
    for (int i=0;names[i];i++) {
        char src[512],dst[512];
        snprintf(src,sizeof(src),SB_ROOT "/input/%s.srs",names[i]);
        snprintf(dst,sizeof(dst),"%s/%s.srs",stage,names[i]);
        if (link(src,dst)) return -1;
    }
    return 0;
}
int geo_fetch(const char *version, const char *dest, unsigned char digest[20]) {
    const char *how=getenv("FETCH");
    FILE *out=fopen(SB_ROOT "/fetches","a");
    if (!out) return -1;
    fprintf(out,"%s\n",version);
    fclose(out);
    if (!strcmp(how,"stall")) {
        while (!access(SB_ROOT "/stall",F_OK)) usleep(20000);
    }
    if (!strcmp(how,"offline")) return -1;
    if (!strcmp(how,"interrupt")) _exit(42);
    if (!strcmp(how,"badfile")) {
        out=fopen(dest,"w");
        if (!out) return -1;
        fputs("broken",out);
        fclose(out);
        return 0;
    }
    const char *sum=getenv("CSV_SHA1");
    for (int i=0; i<20; i++) sscanf(sum+2*i,"%2hhx",digest+i);
    if (!strcmp(how,"checksum")) digest[0]^=1;
    return link(getenv("ARCHIVE"),dest);
}
'''

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    (root/"var/run").mkdir(parents=True)
    (root/"jffs").mkdir()
    folder = root/"jffs/bt10-singbox"
    profile = folder/"profile.json"
    marker = folder/"geo.active"
    runtime = root/"var/run/bt10-singbox"
    worker, cli = root/"worker", root/"api"
    (root/"clock.c").write_text(CLOCK)
    (root/"fetch.c").write_text(CLOCK + FETCH)
    # Copy into the temporary filesystem, so the mock can use link(2).
    fixture = root/"source.gz"
    fixture.write_bytes(ARCHIVE.read_bytes())
    assert hashlib.sha256(fixture.read_bytes()).hexdigest() == SNAPSHOT["sha256"]
    flags = ["cc","-std=gnu99","-Wall","-Wextra","-Werror","-O2","-Wl,--wrap=time",
             f'-DSB_ROOT="{root}"',f'-DSB_BINARY="{BOX}"',f'-DGEO_WORKER="{worker}"',
             f'-DSB_FEEDS_DIR="{SOURCE / "feeds"}"', f'-DSB_GEO_DIR="{GEO / "rules"}"']
    sdk = os.getenv("JSON_C_FLAGS") or sp.check_output(
        ["pkg-config","--cflags","--libs","json-c"],text=True)
    sp.run([*flags, "-I",GEO, GEO/"update.c",GEO/"convert.c",root/"fetch.c",
            "-lz","-lcrypto","-o",worker],check=True)
    sp.run([*flags,HERE/"config.c",SOURCE/"config.c",root/"clock.c",
            *shlex.split(sdk),"-lssl","-lcrypto","-o",cli],check=True)
    env = dict(os.environ,ARCHIVE=str(fixture),FETCH="good",CSV_SHA1=SNAPSHOT["csv_sha1"])
    def clock(offset, day=15):
        env["WHEN"]=str(calendar.timegm(month(offset).replace(day=day).timetuple()))
    def call(body="get"):
        return sp.check_output([cli,body],env=env,text=True)
    def request(body=None,ok=True,notify=0):
        event,response=call(json.dumps(body) if body else "get").split("\n",1)
        data=json.loads(response)
        assert int(event)==notify and data["ok"] is ok,(event,data)
        return data
    def done(state,error="",key="geo"):
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            info=request()[key]
            if info["state"]!="updating":
                assert (info["state"],info["error"])==(state,error),info
                return info
            time.sleep(.1)
        raise RuntimeError("worker did not finish")
    def manual():
        return request(dict(action="geo_update", revision=request()["revision"]))
    def render(tag="CN"):
        call("render")
        sets = json.loads((runtime/"config.json").read_bytes())["route"]["rule_set"]
        assert {"dw-cn", "dw-cnip", "ls-cn", "dw-proxy"} <= {s["tag"] for s in sets}
        return next(Path(s["path"]) for s in sets if s["tag"] == tag)

    clock(0)
    assert request()["geo"]["source"]=="builtin"
    request(dict(action="geo_update",url="https://example.com"),False)
    manual()
    assert done("current")["version"]==SNAPSHOT["month"]
    assert not profile.exists() and not (root/"fetches").exists()
    request(dict(action="save",mode="both",port=7890,enabled=True,
                 outbound=dict(type="vless",uuid="e90dfacb-84ff-4369-8c96-a22cb4bda7ed",server="example.org",server_port=1080)),notify=1)
    assert call("geo_version").strip()=="0" and not call("feeds_version").strip()
    request(dict(action="routing",routing=dict(enabled=True,fallback=-1,
                 rules=[dict(country="CN",target=0)])),notify=1)
    original=profile.read_bytes()
    assert render()==GEO/"rules/CN.srs"
    assert call("geo_version").strip()==BASE.strftime("%Y%m")
    print("PASS builtin, same-month skip, manual without nodes, fixed source, global vs regional controller")
    clock(1)
    env["FETCH"]="stall"
    (root/"stall").touch()
    call("schedule")
    assert request()["geo"]["state"]=="updating"
    assert "progress" in request({"action":"geo_update"},False)["error"]
    call("schedule")
    assert render()==GEO/"rules/CN.srs"
    (root/"stall").unlink()
    info=done("updated")
    assert info["version"]==NEXT and info["source"]=="jffs"
    assert render()==folder/"geo-a/CN.srs"
    assert call("geo_version").strip()==month(1).strftime("%Y%m")
    assert len(list((folder/"geo-a").glob("*.srs")))==250
    assert (root/"fetches").read_text().splitlines()==[NEXT]
    old=marker.read_bytes()
    old_inode=marker.stat().st_ino
    call("schedule")
    assert request()["geo"]==info
    clock(1,16)
    call("schedule")
    assert done("current")["checked"]==int(env["WHEN"])
    assert marker.stat().st_ino==old_inode
    assert profile.read_bytes()==original
    print("PASS automatic rollover, mutex, daily check, no same-month flash writes or profile changes")
    clock(2)
    for mode, error in [("offline","download"), ("badfile","convert"), ("interrupt","interrupted"),
                        ("checksum","verify")]:
        env["FETCH"]=mode
        manual()
        assert done("failed",error)["version"]==NEXT
        assert marker.read_bytes()==old and render()==folder/"geo-a/CN.srs"
    before=(root/"fetches").read_bytes()
    call("schedule")
    assert (root/"fetches").read_bytes()==before and request()["geo"]["state"]=="failed"
    clock(2,16)
    env["FETCH"]="good"
    call("schedule")
    assert done("updated")["version"]==AFTER and render()==folder/"geo-b/CN.srs"
    assert not (runtime/"country.csv.gz").exists() and not (runtime/"geo-stage").exists()
    print("PASS download, gzip, crash and checksum failures preserve active slot, next-day recovery")
    clock(1)
    manual()
    assert done("failed","clock")["version"]==AFTER
    committed=marker.read_bytes()
    marker.write_bytes(bytes([committed[0]^1])+committed[1:])
    assert render()==GEO/"rules/CN.srs"
    marker.write_bytes(committed)
    (folder/"geo-b/CN.srs").write_bytes(b"damaged")
    assert render()==GEO/"rules/CN.srs"
    clock(2,17)
    manual()
    assert done("updated")["version"]==AFTER
    assert render()==folder/"geo-a/CN.srs" and profile.read_bytes()==original
    print("PASS clock rollback guard, damaged metadata and rule fallback, repaired slot, DNS/profile preserved")

    # Replay changed SRS bytes without altering their coverage. An invalid
    # bundle exercises sing-box check independently of downloader validation.
    inputs=root/"input"
    inputs.mkdir()
    for f in (SOURCE/"feeds").glob("*.srs"):
        (inputs/f.name).write_bytes(f.read_bytes())
    assert request()["feeds"]["state"]=="idle"
    assert call("feeds_version").strip()==request()["feeds"]["version"]
    assert request()["routing"].get("boost") is None
    policy=dict(enabled=True,fallback=-1,rules=[])
    for bad in [None, {}, [], [dict(source="dw-cn",target=0)], [dict(source="../CN",target=0)],
                [dict(source="dw-cn",target=0,url="test")]]:
        request(dict(action="routing",routing=dict(policy,boost=bad)),False)
    assert profile.read_bytes()==original
    request(dict(action="routing",routing=policy),notify=1)
    original=profile.read_bytes()
    assert render("dw-cn")==SOURCE/"feeds/dw-cn.srs"
    current=call("feeds_version").strip()
    assert current==request()["feeds"]["version"] and len(current)==12
    request(dict(action="feeds_update",url="https://example.com"),False)
    saved_geo=request()["geo"]
    call("schedule_feeds")
    assert done("current",key="feeds")["source"]=="builtin"
    assert not (folder/"feeds.active").exists()
    # A -> B -> A when an edge misses B. Save the new revision only,
    # both for the read-only snapshot and for writable slots.
    feeds_marker=folder/"feeds.active"
    def unchanged(revision,slot):
        env["UNCHANGED_REVISION"]=str(revision)
        request(dict(action="feeds_update"))
        done("current",key="feeds")
        stamp=feeds_marker.stat()
        saved=feeds_marker.read_bytes()
        assert struct.unpack_from("=ii",saved)==(revision,slot)
        request(dict(action="feeds_update"))
        done("current",key="feeds")
        assert feeds_marker.stat().st_ino==stamp.st_ino
        env["UNCHANGED_REVISION"]=str(revision-1)
        request(dict(action="feeds_update"))
        done("failed","verify","feeds")
        assert feeds_marker.read_bytes()==saved
        del env["UNCHANGED_REVISION"]
    changed=inputs/"dw-cn.srs"
    packed=changed.read_bytes()
    changed.write_bytes(packed[:4]+zlib.compress(zlib.decompress(packed[4:]),1))
    assert changed.read_bytes()!=packed
    call("schedule_feeds")
    assert request()["feeds"]["state"]=="current"
    unchanged(BUILTIN+3,-1)
    assert render("dw-cn")==SOURCE/"feeds/dw-cn.srs"
    request(dict(action="feeds_update"))
    changed_info=done("updated",key="feeds")
    assert changed_info["version"]!=current and changed_info["source"]=="jffs"
    assert call("feeds_version").strip()==changed_info["version"]
    assert render("dw-cn")==folder/"feeds-a/dw-cn.srs" and request()["geo"]==saved_geo
    print("PASS automatic regional feeds, independent daily check and manual supplemental switch")
    live_rule=folder/"feeds-a/dw-cn.srs"
    inode=live_rule.stat().st_ino
    unchanged(BUILTIN+6,0)
    assert live_rule.stat().st_ino==inode
    print("PASS higher revision with identical rule bytes, no repeated marker writes, stale revisions rejected")
    live=feeds_marker.read_bytes()
    # A firmware upgrade supersedes a JFFS snapshot at or below its baseline.
    # The supplemental digest covers the contents independently of the revision.
    for revision in (BUILTIN-1, BUILTIN):
        feeds_marker.write_bytes(struct.pack("=i", revision) + live[4:])
        assert request()["feeds"]["source"] == "builtin"
        assert render("dw-cn") == SOURCE/"feeds/dw-cn.srs"
    feeds_marker.write_bytes(live)
    assert render("dw-cn") == folder/"feeds-a/dw-cn.srs"
    print("PASS newer firmware ignores older and equal JFFS revisions, keeps valid newer slots")
    # The mock uses hard links to temporary staging only. The active slot
    # contains a separate copy, exactly as in production.
    changed.write_bytes(b"invalid SRS")
    request(dict(action="feeds_update"))
    done("failed","check","feeds")
    (root/"interrupt").touch()
    request(dict(action="feeds_update"))
    done("failed","interrupted","feeds")
    (root/"interrupt").unlink()
    assert (folder/"feeds.active").read_bytes()==live and render("dw-cn")==folder/"feeds-a/dw-cn.srs"
    changed.write_bytes(packed)
    clock(2,18)
    call("schedule_feeds")
    assert done("updated",key="feeds")["version"]==current
    assert render("dw-cn")==folder/"feeds-b/dw-cn.srs" and profile.read_bytes()==original
    (folder/"feeds-b/ls-cn.srs").write_bytes(b"broken")
    assert render("dw-cn")==SOURCE/"feeds/dw-cn.srs"
    saved=feeds_marker.read_bytes()
    env["UNCHANGED_REVISION"]=str(BUILTIN+1)
    request(dict(action="feeds_update"))
    done("failed","verify","feeds")
    assert feeds_marker.read_bytes()==saved
    assert marker.read_bytes() and profile.read_bytes()==original
    print("PASS supplemental validation failure, interruption, timed recovery, slot damage and bundled fallback")
