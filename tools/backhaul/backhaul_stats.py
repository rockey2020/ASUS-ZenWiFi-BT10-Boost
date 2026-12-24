#!/usr/bin/env python3
"""只读分析本地 ping 日志及 iperf3 JSON，每份文件单独统计。"""
import argparse
import json
import math
import re
import statistics
import sys
from pathlib import Path


REPLY = re.compile(r"\b\d+\s+bytes from .+?\b(?:icmp_)?seq[= ](\d+)(?=\s|$)", re.I)
RTT = re.compile(r"\btime\s*([=<])\s*(\d+(?:[.,]\d+)?)\s*ms\b", re.I)
TOTAL = re.compile(
    r"^\s*(\d+) packets? transmitted,\s*(\d+) (?:packets? )?received,"
    r"(?:\s*\+?\d+ (?:duplicates?|errors?),)*\s*(\d+(?:[.,]\d+)?)%\s+packet loss\b",
    re.I,
)


def valid(ok, msg):
    if not ok:
        raise ValueError(msg)


def number(x, label, integer=False):
    valid(type(x) in ((int,) if integer else (int, float)) and
          0 <= x <= sys.float_info.max and math.isfinite(x), f"{label} 无效")
    return x


def loss(tx, rx, reported, precision):
    valid(tx > 0 and 0 <= rx <= tx, "收发计数无效")
    actual = (tx - rx) / tx * 100
    valid(0 <= reported <= 100 and abs(reported - actual) < precision,
          "丢包率与收发计数不符")
    return actual


def ping(text):
    seen, times, diffs, notes = set(), [], [], []
    total = prev = last = None
    headers = 0
    duplicates = disorder = censored = gaps = 0
    for line in text.splitlines():
        if re.match(r'^\s*PING6?\s', line):
            headers += 1
            valid(headers == 1 and not seen and not total, "每个文件仅允许一轮 ping")
        if re.search(r'\bpackets? transmitted\b', line, re.I):
            m = TOTAL.match(line)
            valid(m and total is None, "发包汇总无效或存在多轮测试，请分开保存")
            tx, rx, pct = m.groups()
            dup = re.search(r'\b(\d+) duplicates?\b', line, re.I)
            if dup:
                duplicates = max(duplicates, int(dup[1]))
            pct = pct.replace(',', '.')
            precision = 10 ** -len(pct.partition('.')[2])
            total = int(tx), int(rx), loss(int(tx), int(rx), float(pct), precision)
            continue
        m = REPLY.search(line)
        if not m:
            valid(not re.search(r'\b\d+\s+bytes from\b.*\btime[=<]', line, re.I),
                  "回复中的序号无效")
            continue
        valid(total is None, "发包汇总之后又出现回复")
        t = RTT.search(line)
        valid(t, "回复缺少有效 RTT")
        seq = int(m[1])
        valid(seq <= 65535, "需要 16 位 ping 序号")
        if last is not None:
            seq = last + ((seq - last + 32768) % 65536) - 32768
        if seq in seen or 'DUP!' in line.upper():
            duplicates += 1
            prev = None
            continue
        seen.add(seq)
        if last is not None and seq < last:
            disorder += 1
        if last is not None and seq > last + 1:
            gaps += 1
        last = seq if last is None else max(last, seq)
        if t[1] == '<':
            censored += 1
            prev = None
            continue
        rtt = number(float(t[2].replace(',', '.')), "RTT")
        valid(rtt <= sys.float_info.max / 2, "RTT 数值过大")
        if prev is not None and seq == prev[0] + 1:
            diffs.append(abs(rtt - prev[1]))
        times.append(rtt)
        prev = seq, rtt

    valid(seen or (total and total[1] == 0), "没有有效回复或完整的全丢包汇总")
    if total:
        valid(len(seen) == total[1], "唯一回复数与汇总不符，请检查日志是否完整")
        valid(not seen or max(seen) - min(seen) < total[0], "序号范围超过发送包数")
    else:
        notes.append("缺少完整收发汇总，无法计算丢包率")
    n = len(times)
    if n < 100:
        notes.append("精确 RTT 样本少于 100，尾部分位数仅供参考")
    for count, label in ((duplicates, "重复回复"), (disorder, "乱序回复"),
                         (gaps, "序号跳跃"), (censored, "仅有 RTT 上限的回复，已排除")):
        if count:
            notes.append(f"{label} {count} 次")
    times.sort()
    return {
        "n": n, "median": statistics.median(times) if n else None,
        "p95": times[(95*n-1)//100] if n else None,
        "p99": times[(99*n-1)//100] if n else None,
        "pairs": len(diffs), "delta": statistics.mean(diffs) if diffs else None,
        "loss": total[2] if total else None, "notes": notes,
    }


def iperf(text):
    doc = json.loads(text)
    valid(isinstance(doc, dict) and not doc.get('error'), "iperf3 未成功完成")
    try:
        spec = doc['start']['test_start']
        proto, end = spec['protocol'], doc['end']
        valid(isinstance(end, dict) and not spec.get('bidir') and
              not any('bidir' in k for k in end), "仅支持单向 iperf3")
        if proto == 'TCP':
            sender, receiver = end['sum_sent'], end['sum_received']
            send = number(sender['bits_per_second'], "发送吞吐") / 1e6
            recv = number(receiver['bits_per_second'], "接收吞吐") / 1e6
            retries = number(sender['retransmits'], "TCP 重传", True) if 'retransmits' in sender else None
            return (f"TCP 发送 {send:.3f} Mbps，接收 {recv:.3f} Mbps，"
                    f"TCP 重传 {retries if retries is not None else '未知'}（不代表 Wi-Fi MAC 重试）")
        valid(proto == 'UDP', "不支持的 iperf3 协议")
        summary = end.get('sum_received', end.get('sum'))
        jitter = number(summary['jitter_ms'], "UDP jitter")
        sent = number(summary['packets'], "UDP 包数", True)
        lost = number(summary['lost_packets'], "UDP 丢包数", True)
        pct = number(summary['lost_percent'], "UDP 丢包率")
        actual = loss(sent, sent - lost, pct, 0.01)
        return f"UDP jitter {jitter:.3f} ms，丢包 {actual:.3f}%（{lost}/{sent}）"
    except (KeyError, TypeError, AttributeError):
        raise ValueError("iperf3 JSON 缺少有效的 start 或 end 汇总") from None


def fmt(x, unit=' ms'):
    return '未知' if x is None else f"{x:.3f}{unit}"


def report(d):
    line = (f"RTT n={d['n']}，中位数 {fmt(d['median'])}，p95 {fmt(d['p95'])}，"
            f"p99 {fmt(d['p99'])}，连续 RTT 绝对差均值 {fmt(d['delta'])}"
            f"（{d['pairs']} 对），丢包 {fmt(d['loss'], '%')}")
    return line + ''.join(f"\n  提示  {note}" for note in d['notes'])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('logs', nargs='*', type=Path, help='每个文件一轮 ping')
    parser.add_argument('--iperf', action='append', type=Path, default=[], help='iperf3 -J 文件，可重复')
    args = parser.parse_args(argv)
    if not args.logs and not args.iperf:
        parser.error("请指定本地日志")
    code = 0
    for files, reader in ((args.logs, lambda text: report(ping(text))), (args.iperf, iperf)):
        for path in files:
            try:
                valid(path.is_file(), "需要普通文件")
                result = reader(path.read_text(encoding='utf-8-sig'))
                print(f"{path}  {result}")
            except (OSError, ValueError, OverflowError, RecursionError) as exc:
                print(f"{path}  无法分析  {exc}", file=sys.stderr)
                code = 1
    return code


if __name__ == '__main__':
    sys.exit(main())
