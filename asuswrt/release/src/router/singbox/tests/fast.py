#!/usr/bin/env python3
"""Compare every generated IPv4/IPv6 CIDR to an independent DB-IP range expansion."""
from ipaddress import ip_address, summarize_address_range
from pathlib import Path
import struct
import subprocess as sp
import tempfile
import zlib

SOURCE=Path(__file__).resolve().parents[1]
DATA=zlib.decompress((SOURCE/'geo/rules/CN.srs').read_bytes()[4:])
assert DATA[:4]==bytes([1,0,6,1]) and DATA[-2:]==b'\xff\x00'
offset=12
expected={4:[],6:[]}
for _ in range(struct.unpack('>Q',DATA[4:12])[0]):
    n=DATA[offset]
    a=ip_address(DATA[offset+1:offset+1+n])
    b=ip_address(DATA[offset+n+2:offset+2*n+2])
    expected[a.version].extend(str(net) for net in summarize_address_range(a,b))
    offset+=2*n+2
assert offset+2==len(DATA)
with tempfile.TemporaryDirectory() as path:
    exe=Path(path)/'expand'
    src="""
#define SB_FAST_TEST
#include "singbox/config.h"
#include "rc/bt10_fast.h"
static unsigned char buf[SB_FAST_MAX];
int main(int argc,char **argv) {
    size_t size=fread(buf,1,sizeof(buf),stdin);
    return !sb_fast_write(stdout,atoi(argv[1])==6,buf,size);
}
"""
    sp.run(['cc','-std=gnu99','-I',SOURCE.parent,'-o',exe,'-x','c','-','-lz','-lcrypto'],
           input=src,text=True,check=True)
    for family in ('4','6'):
        lines=sp.check_output([exe,family],input=DATA).decode().splitlines()
        assert lines[-2].startswith('swap BT10_new'+family+' BT10_CN'+family)
        actual=[s.split()[2] for s in lines if s.startswith('add ')]
        assert actual==expected[int(family)]
        print('PASS exact IPv'+family+' set,',len(actual),'CIDRs')
    for damaged in (DATA[:30], DATA[:-1],DATA+b'x',DATA[:4]+bytes([255])+DATA[5:],
                    DATA[:12]+b'\x07'+DATA[13:]):
        result=sp.run([exe,'4'],input=damaged,stdout=sp.PIPE)
        assert result.returncode and b'swap ' not in result.stdout
    print('PASS malformed IP databases cannot publish partial sets')
