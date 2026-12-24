#!/usr/bin/env python3
"""只读分析 bt10-link.sh CSV。每份文件应来自同一个接口、同一对端和一次采集。"""
import argparse
import csv
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

HEADER = ('epoch_s,chan,tx_pkts_total,tx_pkts_retries,tx_pkts_retry_exhausted,'
          'tx_pkts_retried,status').split(',')
CHANNEL = re.compile(r'(?:[256]g)?[1-9][0-9]{0,2}(?:[lu]|/(?:20|40|80|160|320)(?:-[0-9]+)?)?')
STATUS = {'chan_missing', 'sta_missing', 'ambiguous', 'partial'}
DEFAULT_GAP = 8


@dataclass
class Stats:
    windows: int = 0
    success: int = 0
    retries: int = 0
    exhausted: int = 0
    retried: int = 0
    failed_windows: int = 0
    failed_frames: int = 0
    invalid: Counter = field(default_factory=Counter)

    @property
    def rate(self):
        return 1000 * self.retries / self.success if self.success else None


def parse(row):
    if len(row) != len(HEADER):
        return None, None, None, '列数错误'
    ts, ch, *counts, status = row
    ch = ch if CHANNEL.fullmatch(ch) else None
    if status != 'ok':
        reason = status if set(status.split('+')) <= STATUS else '状态无效'
    elif not ch:
        reason = '信道无效'
    elif not re.fullmatch('[0-9]{1,12}', ts):
        reason = '时间无效'
    elif not all(re.fullmatch('[0-9]{1,10}', v) and int(v) <= 4294967295 for v in counts):
        reason = '计数无效'
    else:
        return ch, int(ts), tuple(map(int, counts)), None
    return ch, None, None, reason


def analyze(lines, max_gap=DEFAULT_GAP):
    if max_gap <= 0:
        raise ValueError('最大间隔须大于 0 秒')
    reader = csv.reader(lines, strict=True)
    if next(reader, None) != HEADER:
        raise ValueError('表头与 bt10-link.sh 不符')
    channels, invalid = {}, Counter()
    prev = None
    last_line = reader.line_num
    for row in reader:
        if reader.line_num != last_line + 1:
            raise ValueError('存在跨行字段，无法确认采样顺序')
        last_line = reader.line_num
        if row == HEADER:
            raise ValueError('检测到多轮采集，请分文件保存')
        current = parse(row)
        ch, t, counts, error = current
        if ch and ch not in channels:
            channels[ch] = Stats()
        before, prev = prev, current  # 无效行也占据位置，绝不跨行配对
        if before is None:
            continue
        old_ch, old_t, old_counts, old_error = before
        same = ch and ch == old_ch
        if old_error or error:
            reason = '/'.join(dict.fromkeys(filter(None, (old_error, error))))
        elif not same:
            reason = '切换信道'
        elif t <= old_t:
            reason = '时间未递增'
        elif t - old_t > max_gap:
            reason = '间隔过长'
        else:
            stats = channels[ch]
            delta = [a - b for a, b in zip(counts, old_counts)]
            success, retries, exhausted, retried = delta
            if min(delta) < 0:
                reason = '计数回退'
            elif not success:
                reason = '无成功帧'
                if exhausted:
                    stats.failed_windows += 1
                    stats.failed_frames += exhausted
            else:
                stats.windows += 1
                stats.success += success
                stats.retries += retries
                stats.exhausted += exhausted
                stats.retried += retried
                continue
        invalid[reason] += 1
        if same:
            channels[ch].invalid[reason] += 1
    if prev is None:
        raise ValueError('缺少采样行')
    return channels, invalid


def reasons(counts):
    return '，'.join(f'{reason} {n}' for reason, n in counts.items())


def report(channels, invalid):
    valid = sum(s.windows for s in channels.values())
    yield f'有效窗 {valid}，排除窗 {sum(invalid.values())}' + (f'（{reasons(invalid)}）' if invalid else '')
    if not channels:
        yield '  无可识别信道，指标未知'
    for ch, s in channels.items():
        line = f'  信道 {ch}，有效窗 {s.windows}'
        if s.rate is None:
            line += '，无可用增量，重试指标未知'
        else:
            line += (f'，每千成功单播帧重试次数 {s.rate:.3f}'
                     f'，成功帧 Δ{s.success}，重试次数 Δ{s.retries}'
                     f'，耗尽帧 Δ{s.exhausted}，发生重试帧 Δ{s.retried}')
        yield line
        if s.invalid:
            yield f'    同信道排除窗  {reasons(s.invalid)}'
        if s.failed_windows:
            yield (f'    告警  {s.failed_windows} 个无成功帧窗口有耗尽帧 Δ{s.failed_frames}'
                   '，单独记录，未计入上述增量和比率')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', type=Path, nargs='+', help='每份文件一轮采集')
    parser.add_argument('--max-gap', type=int, default=DEFAULT_GAP,
                        help='相邻采样最大间隔，单位秒，默认 8。建议小于采样周期的两倍')
    args = parser.parse_args(argv)
    if args.max_gap <= 0:
        parser.error('--max-gap 必须是正整数')
    code = 0
    for path in args.files:
        try:
            if not path.is_file():
                raise ValueError('需要本地普通文件')
            with path.open(encoding='utf-8-sig', newline='') as stream:
                result = analyze(stream, args.max_gap)
            print(path)
            print(*report(*result), sep='\n')
        except (OSError, ValueError, csv.Error) as exc:
            print(f'{path}  无法分析  {exc}', file=sys.stderr)
            code = 1
    return code


if __name__ == '__main__':
    sys.exit(main())
