#!/usr/bin/env python3
"""Compile the BT10 seed and first-clock-sync paths with isolated rc stubs."""
from pathlib import Path
import subprocess as sp
import sys
import tempfile

sys.dont_write_bytecode = True
from smoke import FILTER_DOMAINS, PACKAGE, installed_filters

RC = PACKAGE.parent / "rc"


def fixture(work):
    agh = (RC / "bt10_adguard.c").read_text()
    ntp = (RC / "ntp.c").read_text()
    # Only copy files inside the temporary directory. Never set the host clock.
    code = r"""
#include <arpa/inet.h>
#include <assert.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <sys/wait.h>
#define SHARE "share"
#define FILTERS "run/data/filters"
#define f_exists(f) (access(f, F_OK) == 0)
#define eval(...) run((char *[]){ __VA_ARGS__, NULL })
static int run(char **argv) {
    pid_t child = fork();
    int status;
    if (!child) { execvp(argv[0], argv); _exit(127); }
    return child < 0 || waitpid(child, &status, 0) != child || status;
}
#define strlcpy(dst,src,n) snprintf(dst,n,"%s",src)
#define nvram_safe_get(k) getenv(k)
#define stop_ntpc() ((void)0)
#define _eval(args,...) record(args)
static void record(char **args) {
    struct in_addr addr;
    assert(!strcmp(args[0],"ntpclient") && !strcmp(args[1],"-h"));
    assert(inet_pton(AF_INET, args[2], &addr) == 1);
    puts(args[2]);
}
"""
    code += agh[agh.index("static int seed_filters("):agh.index("static int prepare_config(")]
    start = ntp.index("static void bt10_ntp_bootstrap(")
    code += ntp[start:ntp.index("#endif", start)]
    # Model the first-sync branch without delivering real signals or timers.
    code += r"""
#define NTP_RETRY_INTERVAL 30
#define bt10_adguard_enabled() managed
#define nvram_get_int(k) ready
static int timers;
#define alarm(n) do { assert((n) == 30); ++timers; } while (0)
static void wake(int sig_cur, int managed, int ready) {
    if (0) {}
"""
    start = ntp.index("else if (bt10_adguard_enabled()")
    code += ntp[start:ntp.index("#endif", start)]
    code += r"""
}
int main(int argc, char **argv) {
    if (argc == 1) return seed_filters();
    setenv("ntp_server0", argv[1], 1);
    setenv("ntp_server1", argv[2], 1);
    wake(SIGCHLD, 1, 0);
    wake(SIGALRM, 0, 0);
    wake(SIGALRM, 1, 1);
    assert(timers == 0);
    wake(-1, 1, 0);
    wake(SIGCHLD, 1, 0);
    wake(SIGCHLD, 1, 0);
    assert(timers == 1);
    wake(SIGALRM, 1, 0);
    assert(timers == 2);
    return 0;
}
"""
    sp.run(["cc", "-std=gnu11", "-Werror=implicit-function-declaration",
            "-x", "c", "-", "-o", work / "startup"], check=True, text=True, input=code)


def main():
    with installed_filters() as share, tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        (work / "share").symlink_to(share, target_is_directory=True)
        fixture(work)
        exe = work / "startup"
        sp.run([exe], cwd=work, check=True)
        dest = work / "run/data/filters"
        assert {p.name for p in dest.iterdir()} == {f"{n}.txt" for n in FILTER_DOMAINS}
        for path in dest.iterdir():
            assert path.read_bytes() == (share / path.name).read_bytes()
        (dest / "21.txt").write_text("updated")
        (dest / "33.txt").unlink()
        sp.run([exe], cwd=work, check=True)
        assert (dest / "21.txt").read_text() == "updated"
        assert (dest / "33.txt").read_bytes() == (share / "33.txt").read_bytes()
        print("PASS five seed files, missing file restored, downloaded update preserved")
        for first, second, expected in [
            ("pool.ntp.org", "time.nist.gov", ["162.159.200.1", "162.159.200.123"]),
            ("192.0.2.3", "time.example", ["192.0.2.3"]),
            ("", "192.0.2.4", ["192.0.2.4"]),
            ("192.0.2.1", "192.0.2.2", ["192.0.2.1", "192.0.2.2"]),
        ]:
            assert sp.check_output([exe, first, second], cwd=work, text=True).splitlines() == expected * 2
        print("PASS numeric NTP cold start, configured addresses, retry timer and child exits")


if __name__ == "__main__":
    main()
