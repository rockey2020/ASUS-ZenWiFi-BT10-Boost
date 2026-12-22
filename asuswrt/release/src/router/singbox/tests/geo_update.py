#!/usr/bin/env python3
"""Replay a pinned CSV with a fake clock and download. Everything after
download (including the real sing-box check, fork/exec, files, locks, masked
API, daily gate and generated config) runs unchanged in an isolated tree.

python3 -B geo_update.py /path/to/sing-box dbip-country-lite-2026-12.csv.gz
"""
import calendar
import datetime
import json
import os
from pathlib import Path
import shlex
import subprocess as sp
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent
GEO = SOURCE / "geo"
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
    const char *sum="54e57bdfda449e0be2dc91c3331e1a6aa6f5d7ac";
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
    flags = ["cc","-std=gnu99","-Wall","-Wextra","-Werror","-O2","-Wl,--wrap=time",
             f'-DSB_ROOT="{root}"',f'-DSB_BINARY="{BOX}"',f'-DGEO_WORKER="{worker}"',
             f'-DSB_GEO_DIR="{GEO / "rules"}"']
    sdk = os.getenv("JSON_C_FLAGS") or sp.check_output(
        ["pkg-config","--cflags","--libs","json-c"],text=True)
    sp.run([*flags, "-I",GEO, GEO/"update.c",GEO/"convert.c",root/"fetch.c",
            "-lz","-lcrypto","-o",worker],check=True)
    sp.run([*flags,HERE/"config.c",SOURCE/"config.c",root/"clock.c",
            *shlex.split(sdk),"-lssl","-lcrypto","-o",cli],check=True)
    env = dict(os.environ,ARCHIVE=str(fixture),FETCH="good")
    def clock(year, month, day=15):
        env["WHEN"]=str(calendar.timegm(datetime.date(year,month,day).timetuple()))
    def call(body="get"):
        return sp.check_output([cli,body],env=env,text=True)
    def request(body=None,ok=True,notify=0):
        event,response=call(json.dumps(body) if body else "get").split("\n",1)
        data=json.loads(response)
        assert int(event)==notify and data["ok"] is ok,(event,data)
        return data
    def done(state,error=""):
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            info=request()["geo"]
            if info["state"]!="updating":
                assert (info["state"],info["error"])==(state,error),info
                return info
            time.sleep(.1)
        raise RuntimeError("worker did not finish")
    def manual():
        return request(dict(action="geo_update", revision=request()["revision"]))
    def render():
        call("render")
        return Path(json.loads((runtime/"config.json").read_bytes())["route"]["rule_set"][0]["path"])

    clock(2026,12)
    assert request()["geo"]["source"]=="builtin"
    request(dict(action="geo_update",url="https://example.com"),False)
    manual()
    assert done("current")["version"]=="2026-12"
    assert not profile.exists() and not (root/"fetches").exists()
    request(dict(action="save",mode="both",port=7890,enabled=True,
                 outbound=dict(type="socks",version="5",server="example.org",server_port=1080)),notify=1)
    assert call("geo_version").strip()=="0"
    request(dict(action="routing",routing=dict(enabled=True,fallback=-1,
                 rules=[dict(country="CN",target=0)])),notify=1)
    original=profile.read_bytes()
    assert render()==GEO/"rules/CN.srs"
    assert call("geo_version").strip()=="202612"
    print("PASS builtin, same-month skip, manual without nodes, fixed source, global vs regional controller")
    clock(2027,1)
    env["FETCH"]="stall"
    (root/"stall").touch()
    call("schedule")
    assert request()["geo"]["state"]=="updating"
    assert "progress" in request({"action":"geo_update"},False)["error"]
    call("schedule")
    assert render()==GEO/"rules/CN.srs"
    (root/"stall").unlink()
    info=done("updated")
    assert info["version"]=="2027-01" and info["source"]=="jffs"
    assert render()==folder/"geo-a/CN.srs"
    assert call("geo_version").strip()=="202701"
    assert len(list((folder/"geo-a").glob("*.srs")))==250
    assert (root/"fetches").read_text().splitlines()==["2027-01"]
    old=marker.read_bytes()
    old_inode=marker.stat().st_ino
    call("schedule")
    assert request()["geo"]==info
    clock(2027,1,16)
    call("schedule")
    assert done("current")["checked"]==int(env["WHEN"])
    assert marker.stat().st_ino==old_inode
    assert profile.read_bytes()==original
    print("PASS automatic rollover, mutex, daily check, no same-month flash writes or profile changes")
    clock(2027,2)
    for mode, error in [("offline","download"), ("badfile","convert"), ("interrupt","interrupted"),
                        ("checksum","verify")]:
        env["FETCH"]=mode
        manual()
        assert done("failed",error)["version"]=="2027-01"
        assert marker.read_bytes()==old and render()==folder/"geo-a/CN.srs"
    before=(root/"fetches").read_bytes()
    call("schedule")
    assert (root/"fetches").read_bytes()==before and request()["geo"]["state"]=="failed"
    clock(2027,2,16)
    env["FETCH"]="good"
    call("schedule")
    assert done("updated")["version"]=="2027-02" and render()==folder/"geo-b/CN.srs"
    assert not (runtime/"country.csv.gz").exists() and not (runtime/"geo-stage").exists()
    print("PASS download, gzip, crash and checksum failures preserve active slot, next-day recovery")
    clock(2027,1)
    manual()
    assert done("failed","clock")["version"]=="2027-02"
    committed=marker.read_bytes()
    marker.write_bytes(bytes([committed[0]^1])+committed[1:])
    assert render()==GEO/"rules/CN.srs"
    marker.write_bytes(committed)
    (folder/"geo-b/CN.srs").write_bytes(b"damaged")
    assert render()==GEO/"rules/CN.srs"
    clock(2027,2,17)
    manual()
    assert done("updated")["version"]=="2027-02"
    assert render()==folder/"geo-a/CN.srs" and profile.read_bytes()==original
    print("PASS clock rollback guard, damaged metadata and rule fallback, repaired slot, DNS/profile preserved")
