#!/usr/bin/env python3
"""Differential BT10 settings check using ARM libshared and the OEM length gate.

Run only on trusted build products. NVRAM is stubbed. No service or device writes.
The two outputs are compared in memory. Only metadata is exported.
"""
import argparse
import csv
import os
from pathlib import Path
import shlex
import struct
import subprocess
import tempfile

router = Path(__file__).resolve().parents[1] / "asuswrt/release/src/router"
prelude = r"""
#include <assert.h>
#include <dlfcn.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
struct nvram_tuple {
    char *name, *value;
    unsigned short len, type, acc_level, enc;
    struct nvram_tuple *next;
};
_Static_assert(sizeof(struct nvram_tuple)==20, "BT10 SDK uses ARM32");
#define dbg(...) ((void)0)
#define _dprintf(...) ((void)0)
#define RTCONFIG_NVRAM_ENCRYPT 1
/* Check the dispatch to the encryption hook without handling any secrets. */
static int dispatched;
static void set_enc_nvram(char *key, char *input, char *output) {
    assert(key && input && output);
    dispatched++;
}
"""
test = r"""
struct scenario { char *mode, *node, *country, *smart, *lan; };
static const struct scenario cases[] = {
    {NULL, NULL, NULL, NULL, NULL}, {"1","0","CN/01","7","192.0.2.11"},
    {"1","0","US/01","3","NONE"}, {"1","0","EU/01","0",NULL},
    {"3","0","CN/01","7","192.0.2.12"}, {"3","1","US/01","3",NULL},
    {"1","1","EU/01","0",NULL}, {"2","0",NULL,NULL,"NONE"}
};
static const struct scenario *profile;
char *nvram_get(const char *key) {
    if (!strcmp(key, "sw_mode")) return profile->mode;
    if (!strcmp(key, "re_mode")) return profile->node;
    if (!strcmp(key, "territory_code")) return profile->country;
    if (!strcmp(key, "smart_connect_selif")) return profile->smart;
    if (!strcmp(key, "IpAddr_Lan")) return profile->lan;
    return NULL;
}
char *wlcsm_nvram_get(const char *key) {return nvram_get(key);}
static void check(struct nvram_tuple *t,char *value,int reject) {
    char output[1];
    dispatched=0;
    int status=nvram_check(t->name,value,t,output);
    int encoded=!reject && t->enc==1;
    assert(dispatched==encoded);
    assert(status==(reject ? 1 : encoded ? 2 : 0));
}
static int lengths(struct nvram_tuple *t) {
    static char value[65538];
    if (!strcmp(t->name,"vpn_serverx_clientlist") || !strcmp(t->name,"pptpd_clientlist")) {
        /* The account list uses its own per-field limits. */
        check(t,"",0);
        check(t,"<example>sample<example2>sample",0);
        memset(value,'a',sizeof(value));
        value[0]='<'; value[65]='>'; value[176]=0;
        check(t,value,0);
        value[176]='a'; value[177]=0; check(t,value,1);
        value[65]='a'; value[66]='>'; value[72]=0; check(t,value,1);
        return 5;
    }
    size_t n=t->len;
    check(t,"",0);
    if (n) {
        memset(value,'a',n);
        value[n-1]=0; check(t,value,0);
    }
    value[n? n-1:0]='b'; value[n]=0; check(t,value,0);
    value[n]='x'; value[n+1]=0; check(t,value,1);
    return n?4:3;
}
static void record(const char *s) {
    int n=s?(int)strlen(s):-1;
    assert(fwrite(&n,1,sizeof(n),stdout)==sizeof(n));
    if (n>0) assert(fwrite(s,1,n,stdout)==(size_t)n);
}
int main(void) {
    const char *tables[]={"router_defaults","router_state_defaults",
                          "router_prefix_defaults","router_defaults_override_type1"};
    profile=cases;
    void *lib=dlopen("libshared.so",RTLD_LAZY|RTLD_GLOBAL);
    if (!lib) {fprintf(stderr,"%s\n",dlerror());return 1;}
    const char *(*get)(const char *)=dlsym(lib,"nvram_default_get");
    assert(get);
    for (int j=0;j<4;j++) {
        struct nvram_tuple *entries=dlsym(lib,tables[j]);
        assert(entries && entries[0].name);
        for (int i=0;entries[i].name;i++) {
            struct nvram_tuple *t=entries+i;
            assert(i<10000 && t->name[0]);
            record(t->name); record(t->value);
            assert(fwrite(&t->len,1,8,stdout)==8);
            int boundary=j<2 && strcmp(t->name,"rc_service") ? lengths(t) : 0;
            int reads=0;
            for (size_t k=0;k<sizeof(cases)/sizeof(cases[0]);k++) {
                profile=cases+k;
                const char *result=get(t->name);
                if (!strcmp(t->name,"lan_ipaddr") && profile->lan && strcmp(profile->lan,"NONE"))
                    assert(result && !strcmp(profile->lan,result));
                record(result); reads++;
                if (!j && !strncmp(t->name,"wl_",3)) {
                    for (int band=0; band<3; band++) for(int guest=0; guest<=1; guest++) {
                        char key[128];
                        int n=snprintf(key,sizeof(key),"wl%d%s%s",band,guest?".1":"",t->name+2);
                        assert(n>0 && (size_t)n<sizeof(key));
                        result=get(key);
                        if (guest && !strcmp(t->name,"wl_bss_enabled"))
                            assert(result && !strcmp(result,"0"));
                        record(result); reads++;
                    }
                }
            }
            fprintf(stderr,"%s\t%d\t%s\t%hu\t%d\t%d\n",tables[j],i,t->name,t->len,reads,boundary);
        }
    }
    if (fflush(stdout) || ferror(stdout)) return 1;
    fprintf(stderr,"DONE\n");
    return 0;
}
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    web = (router / "httpd/web.c").read_text(encoding="latin1")
    start = web.index("static\nint nvram_check(")
    source = prelude + web[start:web.index("\n}", start)+2] + test
    with tempfile.TemporaryDirectory() as directory:
        exe = str(Path(directory) / "settings")
        compiler = shlex.split(os.environ.get("CC", "arm-linux-gcc"))
        subprocess.run(compiler + ["-std=gnu11", "-UNDEBUG", "-Wl,-E", "-O2", "-x", "c", "-", "-ldl",
                                   "-o", exe], input=source, text=True, check=True)
        def run(root):
            root = root.resolve()
            cmd = [os.environ.get("QEMU_ARM", "qemu-arm"), "-L", root,
                   root/"lib/ld-linux.so.3", "--library-path", f"{root}/lib:{root}/usr/lib", exe]
            proc = subprocess.run(cmd, cwd=directory, capture_output=True, timeout=180)
            if proc.returncode:
                raise RuntimeError(proc.stderr[-600:].decode(errors="replace"))
            lines = proc.stderr.decode().splitlines()
            if not proc.stdout or not lines or lines.pop() != "DONE":
                raise RuntimeError("Incomplete output from the ARM settings test")
            rows = [line.split("\t") for line in lines]
            expected = {"router_defaults": 0, "router_state_defaults": 0,
                        "router_prefix_defaults": 0, "router_defaults_override_type1": 0}
            offset = 0

            def record():
                nonlocal offset
                size, = struct.unpack_from("<i", proc.stdout, offset)
                offset += 4
                if size == -1:
                    return None
                if size < 0 or offset + size > len(proc.stdout):
                    raise RuntimeError("Incomplete settings record")
                offset += size
                return proc.stdout[offset-size:offset]

            for row in rows:
                if len(row) != 6 or row[0] not in expected or not row[2]:
                    raise RuntimeError("Invalid settings metadata")
                name, index, key, limit, reads, checks = row
                wireless = name == "router_defaults" and key.startswith("wl_")
                lengths = 0
                if name in ("router_defaults", "router_state_defaults") and key != "rc_service":
                    lengths = 4 if int(limit) else 3
                    if key in ("vpn_serverx_clientlist", "pptpd_clientlist"):
                        lengths = 5
                if (int(index), int(reads), int(checks)) != (expected[name], 56 if wireless else 8, lengths):
                    raise RuntimeError(f"Missing checks for {name} row {index}")
                if record() != key.encode():
                    raise RuntimeError("NVRAM key and metadata differ")
                record()  # Stored default, which may be NULL.
                if struct.unpack_from("<H", proc.stdout, offset)[0] != int(limit):
                    raise RuntimeError("NVRAM byte limit and metadata differ")
                offset += 8
                for _ in range(int(reads)):
                    record()
                expected[name] += 1
            if offset != len(proc.stdout) or not all(expected.values()):
                raise RuntimeError("Missing NVRAM table")
            return proc.stdout, rows
        before, rows = run(args.baseline)
        after, current = run(args.candidate)
        if before != after or current != rows:
            raise RuntimeError("NVRAM table metadata, stored defaults or ARM lookup results differ")
        if args.out:
            with args.out.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(["table", "row", "key", "byte_limit", "lookup_comparisons", "length_checks"])
                writer.writerows(rows)
        for name in dict.fromkeys(row[0] for row in rows):
            part = [r for r in rows if r[0] == name]
            print(f"PASS {name}: {len(part)} rows, {sum(int(r[4]) for r in part)} ARM lookups, "
                  f"{sum(int(r[5]) for r in part)} length checks")


if __name__ == "__main__":
    main()
