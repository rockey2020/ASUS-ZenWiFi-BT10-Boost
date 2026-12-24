#!/usr/bin/env python3
"""Run a private LAN A/B trial from the wired Linux PC at the mesh node."""
from pathlib import Path
import argparse, ipaddress, os, shutil, subprocess, time
import backhaul_stats as stats

def private(s):
    addr=ipaddress.IPv4Address(s)
    if not any(addr in ipaddress.ip_network(block) for block in
               ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')):
        raise ValueError('仅支持自有局域网内的 RFC1918 IPv4 地址')
    return str(addr)

def rate(s):
    if s=='max':
        return s
    if not s.isascii() or not s.isdecimal() or not 1<=int(s)<=10000:
        raise ValueError('速率请填写 1–10000 的整数，单位 Mbps，或显式指定 max')
    return str(int(s))+'M'

def load_args(host,seconds,r,direction):
    if direction not in ('up','down'):
        raise ValueError('方向无效')
    return (['iperf3','-c',private(host),'-t',str(seconds),'-J']+
            (['-R'] if direction=='down' else [])+([] if r=='max' else ['-b',rate(r)]))

def one(host,seconds,folder,direction,r):
    name=folder/(direction+'.log')
    ping=['ping','-D','-n','-i','0.2','-W','1','-c',str(seconds*5),host]
    traffic=load_args(host,seconds,r,direction) if direction!='idle' else None
    env=dict(os.environ,LC_ALL='C')
    with name.open('x') as output:
        with subprocess.Popen(ping,stdout=output,env=env) as proc:
            try:
                if traffic:
                    path=folder/(direction+'.json')
                    with path.open('x') as f:
                        subprocess.run(traffic,stdout=f,env=env,check=True,timeout=seconds+20)
                if proc.wait(timeout=seconds+8) not in (0,1):
                    raise ValueError('ping 执行失败')
            finally:
                if proc.poll() is None:
                    proc.terminate()
    d=stats.ping(name.read_text())
    detail=stats.iperf(path.read_text()) if traffic else ''
    return d,detail

def run(args):
    host=private(args.server)
    for r in (args.up,args.down):
        rate(r)
    if not 30<=args.seconds<=300:
        raise ValueError('每轮时长须为 30–300 秒')
    for cmd in ['ping','iperf3']:
        if not shutil.which(cmd):
            raise ValueError('未找到 '+cmd)
    args.output.mkdir(mode=0o700,parents=False,exist_ok=False)
    baseline=None
    with (args.output/'summary.txt').open('x') as f:
        def log(s):
            print(s,flush=True)
            print(s,file=f,flush=True)
        log(f'每轮 {args.seconds}s。目标速率上行 {rate(args.up)}，下行 {rate(args.down)}。时间为 Unix 秒。')
        for direction,r in [('idle',None),('up',args.up),('down',args.down)]:
            if direction!='idle':
                time.sleep(10)
            log(f'{direction} start={int(time.time())}')
            d,detail=one(host,args.seconds,args.output,direction,r)
            log(f'{direction} end={int(time.time())} '+stats.report(d))
            if detail:
                log(detail)
            if direction=='idle':
                baseline=d['p95']
                if baseline is None:
                    raise ValueError('未得到基线 RTT，已停止后续负载')
            elif d['p95'] is not None:
                log(f'{direction} p95 相对空闲变化 {d["p95"]-baseline:+.3f} ms')

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('server',help='可信内网中已启动 iperf3 的有线电脑 IPv4')
    p.add_argument('output',type=Path,help='新建结果目录，拒绝覆盖')
    p.add_argument('--seconds',type=int,default=60)
    p.add_argument('--up',required=True,help='节点到主路由 Mbps 或 max')
    p.add_argument('--down',required=True,help='主路由到节点 Mbps 或 max')
    try:run(p.parse_args())
    except (OSError,ValueError,subprocess.SubprocessError) as e:p.error(str(e))

if __name__=='__main__':main()
