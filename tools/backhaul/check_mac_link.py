"""Offline, no live traffic. Mock iputils and macOS text with realistic sequence origins."""
import csv, os, subprocess, tempfile, statistics
from pathlib import Path
script=Path(__file__).resolve().parent/'mac-link.sh'
with tempfile.TemporaryDirectory() as tmp:
    w=Path(tmp)
    for name,data in [('uname','#!/bin/sh\necho "$SYSTEM"\n'),('ping','''#!/usr/bin/env python3
import os,sys
darwin=os.environ['SYSTEM']=='Darwin'
n=int(sys.argv[sys.argv.index('-c')+1])
host=sys.argv[-1]
mode=os.environ['MODE']
if mode=='nofast' and n==400:sys.exit(2)
assert host in ('192.168.123.1','192.168.123.55')
print('PING '+host)
m=0
for i in reversed(range(n)):
 if mode=='lost' or (host.endswith('.55') and i in (0,9,119)):continue
 seq=i if darwin else i+1
 m+=1
 line=f"64 bytes from {host}: icmp_seq={seq} ttl=64 time={i%100+0.25:.3f} ms"
 print(line)
 if i==3:print(line+" (DUP!)")
if mode=='corrupt':m-=1
print(f"{n} packets transmitted, {m} "+('packets ' if darwin else '')+'received, 0% packet loss')
''')]:
        (w/name).write_text(data)
        (w/name).chmod(0o700)
    def run(*args,sys='Darwin',mode='normal',ok=True,**env):
        o=subprocess.run(['sh',str(script),*args],cwd=w,capture_output=True,text=True,
          env=dict(os.environ,PATH=str(w)+':'+os.environ['PATH'],SYSTEM=sys,MODE=mode,**env))
        assert (o.returncode==0)==ok,(o,ok)
        if not ok:return
        folder=Path(o.stdout.splitlines()[0][8:])
        for f in folder.iterdir():
            assert '192.168' not in f.read_text()
        return folder,list(csv.DictReader((folder/'summary.csv').read_text().splitlines()))
    os.environ.update(BT10_ROUTER='192.168.123.1',BT10_NODE='192.168.123.55')
    for osname in ['Darwin','Linux']:
        p,rows=run('pair',sys=osname)
        assert len(rows)==2 and rows[0]['received']=='120' and rows[1]['loss_pct']=='2.50'
        paired=list(csv.reader((p/'paired.csv').open()))[1:]
        assert len(paired)==120 and [int(i) for i,x,y in paired if y=='NA']==[1,10,120]
        assert paired[0][1]=='0.25'
        _,rows=run(sys=osname)
        assert len(rows)==3 and rows[1]['sent']=='400'
        assert rows[0]['p95_ms']=='94.250' and rows[0]['p99_ms']=='98.250'
        assert abs(float(rows[0]['stddev_ms'])-statistics.pstdev(range(100)))<.00051
        assert [r['phase'] for r in run(sys=osname,mode='nofast')[1]]==['A1','A2']
        assert run('pair',sys=osname,mode='lost')[1][0]['p95_ms']=='NA'
        run('pair',sys=osname,mode='corrupt',ok=False)
        print('PASS mock',osname,'normal, dual, out-of-order, duplicates, loss, missing, unavailable fast, invalid summary, address removal')
    for bad in ['224.1.1.1','172.32.0.1','-a','10.0.0.255','192.168.123.1','127.0.0.1','192.168.1.1\n10.0.0.1','8.8.8.8']:
        run('pair',BT10_NODE=bad,ok=False)
    print('PASS 8 invalid second targets')
