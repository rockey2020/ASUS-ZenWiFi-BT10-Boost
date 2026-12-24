#!/usr/bin/env python3
"""离线复核 lan_trial.py 的上行试验，仅打印建议，不修改设备。"""
import argparse
import json
import re
from pathlib import Path

import backhaul_stats as stats
from lan_trial import private

MIN_KBIT = 1_000
MAX_KBIT = 10_000_000


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read_trial(folder):
    summary = (folder / 'summary.txt').read_text()
    match = re.match(r'每轮 (\d+)s。目标速率上行 (max|\d+M)，', summary)
    require(match, '无法识别 lan_trial 记录')
    seconds = int(match[1])
    target = 0 if match[2] == 'max' else int(match[2][:-1]) * 1000
    require(30 <= seconds <= 300 and (match[2] == 'max' or MIN_KBIT <= target <= MAX_KBIT),
            '时长或业务速率无效')
    raw = (folder / 'up.json').read_text()
    stats.iperf(raw)
    doc = json.loads(raw)
    start = doc['start']
    spec = start['test_start']
    require(spec['protocol'] == 'TCP' and spec['reverse'] == 0 and
            spec['duration'] == seconds and spec['num_streams'] == 1 and
            spec.get('target_bitrate', target * 1000) == target * 1000, '上行 TCP 参数不符')
    link, = start['connected']
    host = private(link['remote_host'])
    local = private(link['local_host'])
    require(local != host and start['connecting_to']['host'] == host, '测试端点不符')
    stamp = stats.number(start['timestamp']['timesecs'], '测试时间', True)
    windows = {}
    for phase in ('idle', 'up'):
        events = re.findall(rf'^{phase} (start|end)=(\d+)\b', summary, re.M)
        require([event for event, _ in events] == ['start', 'end'], '起止记录不完整')
        begin, end = (int(value) for _, value in events)
        require(seconds - 1 <= end - begin <= seconds + 10, '测量时长不符')
        windows[phase] = (begin, end)
    require(windows['idle'][1] < windows['up'][0] and
            0 <= stamp - windows['up'][0] <= 2, '上行日志时间不符')
    for side in ('sum_sent', 'sum_received'):
        elapsed = stats.number(doc['end'][side]['seconds'], '传输时长')
        require(.95 * seconds <= elapsed <= 1.1 * seconds, '上行传输时长不符')
    speed = doc['end']['sum_received']['bits_per_second'] / 1000
    require(0 < speed <= MAX_KBIT * 110 // 100, '无有效吞吐')
    if target:
        require(.9 * target <= speed <= 1.1 * target, '常规业务速率未稳定达到目标')
    p95 = []
    for name in ('idle', 'up'):
        log = (folder / (name + '.log')).read_text()
        require(log.startswith('PING ' + host + ' '), 'ping 目标不符')
        info = stats.ping(log)
        require(not info['notes'] and info['n'] == seconds * 5 and info['loss'] == 0,
                '丢包、异常回复或样本不完整')
        # lan_trial runs Linux ping -D. Reject copied or mismatched phases.
        replies = re.findall(r'^\[(\d+(?:\.\d+)?)\] \d+ bytes from (\S+):', log, re.M)
        begin, end = windows[name]
        require(len(replies) == info['n'] and all(
            ip == host and begin <= float(ts) < end + 1 for ts, ip in replies),
            '回复来源或时间窗口不符')
        p95.append(info['p95'])
    return (local, host, seconds), stamp, target, speed, p95[0], p95[1] - p95[0]


def advise(folders):
    groups = {True: [], False: []}
    endpoints, dates, targets, idle = set(), [], set(), []
    for path in folders:
        try:
            key, stamp, target, speed, base, rise = read_trial(Path(path))
        except (OSError, ValueError, KeyError, TypeError, IndexError, AttributeError) as exc:
            raise ValueError(f'{path} 数据无效，{exc}') from exc
        endpoints.add(key)
        dates.append(stamp)
        if target:
            targets.add(target)
        groups[target == 0].append((speed, rise))
        idle.append(base)
    full, normal = groups[True], groups[False]
    require(min(len(full), len(normal)) >= 3, '至少需要三轮 max 和三轮常规上行')
    require(len(endpoints) == 1 and len(targets) == 1, '端点、时长和常规业务目标必须一致')
    dates.sort()
    seconds = next(iter(endpoints))[2]
    require(all(b - a >= seconds for a, b in zip(dates, dates[1:])), '记录重复或重叠')
    require(0 < min(idle) and max(idle) <= 10 and max(idle) - min(idle) <= 3, '空闲延迟过高或波动过大')
    for group in (full, normal):
        rates = [speed for speed, _ in group]
        require(max(rates) <= 1.15 * min(rates), '吞吐波动超过 15%')
    minimum = min(speed for speed, _ in full)
    target = next(iter(targets))
    require(minimum >= 10000 and target * 100 <= minimum * 70, '满载吞吐偏低或常规负载过高')
    rises = [delta for _, delta in full]
    require(min(rises) >= 15 and max(rises) <= 2 * min(rises), '满载 P95 膨胀不明显或不稳定')
    require(max(delta for _, delta in normal) <= 5, '常规业务 P95 已恶化')
    # Multiply before dividing so exact kbit/s boundaries survive rounding.
    start = int(minimum * 85 / 100)
    require(MIN_KBIT <= start <= MAX_KBIT, '起点超出支持范围')
    return start, int(minimum * 70 / 100), min(MAX_KBIT, int(minimum * 95 / 100))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('trials', nargs='+', type=Path, help='各次 lan_trial.py 的结果目录')
    try:
        start, low, high = advise(parser.parse_args().trials)
    except ValueError as exc:
        parser.error(f'不给出上行建议，{exc}')
    print(f'仅供上行对照试验，起点 {start} kbit/s，试探范围 {low}–{high} kbit/s。')
    print('未修改任何设置。复测若延迟、丢包或业务吞吐恶化，请恢复原设置。')


if __name__ == '__main__':
    main()
