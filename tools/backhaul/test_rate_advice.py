import json
from pathlib import Path
import tempfile
import unittest

from rate_advice import advise


class Advice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dirs = [Path(tmp.name) / str(i) for i in range(6)]
        for i in range(6):
            self.trial(i)

    def trial(self, i, *, host='192.168.1.2', speed=None, target=50, base=2, rise=None,
              reverse=0, loss=0, stamp=None):
        folder = self.dirs[i]
        folder.mkdir(exist_ok=True)
        stamp = stamp or 1700000000 + i * 300
        target = target if i >= 3 else 0
        rate = str(target) + 'M' if target else 'max'
        if speed is None:
            speed = target or 100
        if rise is None:
            rise = 2 if target else 25
        (folder / 'summary.txt').write_text(f'每轮 30s。目标速率上行 {rate}，下行 5M。时间为 Unix 秒。\n'
            f'idle start={stamp-40}\nidle end={stamp-10} RTT\nup start={stamp}\nup end={stamp+30} RTT\n')
        for name, value in [('idle', base), ('up', base + rise)]:
            n = 150 - loss
            log = f'PING {host} ({host})\n'
            begin = stamp if name == 'up' else stamp - 40
            log += ''.join(f'[{begin+j/5:.6f}] 64 bytes from {host}: icmp_seq={j+1} time={value} ms\n' for j in range(n))
            log += f'150 packets transmitted, {n} received, {loss*100/150:.2f}% packet loss\n'
            (folder / (name + '.log')).write_text(log)
        start = dict(timestamp=dict(timesecs=stamp), connecting_to=dict(host=host),
                     connected=[dict(remote_host=host, local_host='192.168.1.3')],
                     test_start=dict(protocol='TCP', reverse=reverse, duration=30,
                                     num_streams=1, target_bitrate=target * 1000000))
        stats = dict(seconds=30, bits_per_second=speed * 1000000)
        (folder / 'up.json').write_text(json.dumps(dict(start=start, end=dict(sum_sent=stats, sum_received=stats))))

    def test_success(self):
        self.trial(0, speed=110)
        self.assertEqual(advise(self.dirs), (85000, 70000, 95000))

    def test_reject(self):
        for i, params in [(0, dict(speed=0)), (0, dict(speed=130)), (0, dict(host='192.168.1.4')),
                          (0, dict(reverse=1)), (1, dict(stamp=1700000000)), (1, dict(loss=1)),
                          (1, dict(rise=8)), (1, dict(rise=55)), (2, dict(base=13)),
                          (3, dict(rise=8)), (4, dict(speed=35)), (5, dict(target=49))]:
            with self.subTest(params=params):
                self.trial(i, **params)
                with self.assertRaises(ValueError):
                    advise(self.dirs)
                self.trial(i)

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            advise(self.dirs[:-1])
        (self.dirs[3] / 'idle.log').write_text((self.dirs[4] / 'idle.log').read_text())
        with self.assertRaises(ValueError):
            advise(self.dirs)
        (self.dirs[3] / 'idle.log').write_text('')
        with self.assertRaises(ValueError):
            advise(self.dirs)

    def test_multigig_rates(self):
        for speed, expected in [
            (4000, (3_400_000, 2_800_000, 3_800_000)),
            (10000, (8_500_000, 7_000_000, 9_500_000)),
            # Measured throughput has 10% tolerance. Advice never exceeds 10 Gbit/s.
            (11000, (9_350_000, 7_700_000, 10_000_000)),
        ]:
            with self.subTest(speed=speed):
                target = speed * 70 // 100
                for i in range(6):
                    self.trial(i, speed=speed if i < 3 else target, target=target)
                self.assertEqual(advise(self.dirs), expected)

    def test_invalid_business_target(self):
        self.trial(3, target=10001)
        with self.assertRaisesRegex(ValueError, '业务速率无效'):
            advise(self.dirs)

    def test_limits(self):
        for speed in (9, 11001):
            for i in range(6):
                self.trial(i, speed=speed if i < 3 else 5, target=5)
            with self.assertRaises(ValueError):
                advise(self.dirs)


if __name__ == '__main__':
    unittest.main()
