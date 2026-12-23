#!/usr/bin/env python3
"""Exercise the production listener ownership check with real Linux sockets."""
from pathlib import Path
import subprocess as sp
import tempfile

SOURCE = Path(__file__).resolve().parents[1]
rc = (SOURCE.parent / "rc/bt10_singbox.c").read_text()
config = (SOURCE / "config.c").read_text()

fixture = r'''
#include "config.h"
#include <arpa/inet.h>
#include <assert.h>
#include <dirent.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>

static int tables, dirs;
static FILE *table(const char *name,const char *mode) {
    ++tables;
    return fopen(name, mode);
}
static DIR *directory(const char *name) {
    ++dirs;
    return opendir(name);
}
#define fopen table
#define opendir directory
'''
fixture += config[config.index("int sb_owned("):config.index("int sb_settings(")]
fixture += rc[rc.index("enum sb_table {"):rc.index("static int sb_ready(")]
fixture += r'''
static int bind_port(int family, int type, struct sb_listener *listener) {
    struct sockaddr_storage addr = { .ss_family = family };
    socklen_t len = family == AF_INET ? sizeof(struct sockaddr_in) : sizeof(struct sockaddr_in6);
    if (family == AF_INET)
        ((struct sockaddr_in *)&addr)->sin_addr.s_addr=htonl(INADDR_LOOPBACK);
    else
        ((struct sockaddr_in6 *)&addr)->sin6_addr=in6addr_loopback;
    int fd=socket(family,type,0);
    assert(fd>=0 && !bind(fd,(struct sockaddr *)&addr,len));
    assert(!getsockname(fd,(struct sockaddr *)&addr,&len));
    listener->port=ntohs(family==AF_INET ? ((struct sockaddr_in *)&addr)->sin_port :
                                          ((struct sockaddr_in6 *)&addr)->sin6_port);
    return fd;
}

static int ready(struct sb_listener *list, int n) {
    struct sb_listener copy[8];
    memcpy(copy,list,n*sizeof(*list));
    tables=dirs=0;
    return sb_listeners(getpid(),SB_CONFIG,copy,n);
}

int main(void) {
    struct sb_listener ports[8];
    int fds[8];
    for (int i=0;i<8;++i) {
        int v6=i>=6, udp=i==5 || i==7;
        ports[i]=(struct sb_listener){
            v6 ? (udp ? SB_UDP6 : SB_TCP6) : (udp ? SB_UDP4 : SB_TCP4),
            v6 ? "00000000000000000000000001000000" : "0100007F", 0, 0
        };
        fds[i]=bind_port(v6?AF_INET6:AF_INET,udp?SOCK_DGRAM:SOCK_STREAM,&ports[i]);
        if (!udp) assert(!listen(fds[i],1));
    }
    assert(ready(ports,5) && tables==1 && dirs==1);
    assert(ready(ports,8) && tables==4 && dirs==1);
    assert(!sb_listeners(getpid(),SB_SERVER_CONFIG,ports,8));
    puts("PASS five TCP and mixed IPv4/IPv6 TCP/UDP listeners, one scan per table and fd directory");

    ports[0].address="0200007F";
    assert(!ready(ports,8));
    ports[0].address="0100007F";
    /* The parent still owns the missing socket. A duplicate descriptor
     * for a different listener cannot make the child appear ready. */
    pid_t child=fork();
    assert(child>=0);
    if (!child) {
        assert(dup2(fds[1],fds[0])==fds[0]);
        _exit(ready(ports,8) || !ready(ports+1,7));
    }
    int status;
    assert(waitpid(child,&status,0)==child && WIFEXITED(status) && !WEXITSTATUS(status));
    close(fds[0]);
    assert(!ready(ports,8));
    fds[0]=bind_port(AF_INET,SOCK_STREAM,&ports[0]);
    assert(!ready(ports,8));
    assert(!listen(fds[0],1) && ready(ports,8));
    puts("PASS wrong config, address, process, dup, closed or unready port rejected; new listener detected");
}
'''

with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / "worker"
    sp.run(["cc", "-std=gnu99", "-Wall", "-Wextra", "-Werror", "-I", SOURCE,
            f'-DSB_BINARY="{exe}"', f'-DSB_ROOT="{tmp}"', "-x", "c", "-", "-o", exe],
           input=fixture, text=True, check=True)
    sp.run([exe, "run", "-c", Path(tmp)/"var/run/bt10-singbox/config.json"], check=True)
