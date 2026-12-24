import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

from backhaul_stats import ping, iperf, main


def reply(n, t, field='icmp_seq'):
    return f"64 bytes from node: {field}={n} ttl=64 time={t} ms\n"


def sample(proto, **end):
    return json.dumps(dict(start=dict(test_start=dict(protocol=proto)), end=end))


class PingTests(unittest.TestCase):
    def test_iputils(self):
        d = ping(''.join(reply(i, i) for i in range(1, 101)) +
                 '100 packets transmitted, 100 received, 0% packet loss, time 99000ms\n')
        self.assertEqual((d['median'], d['p95'], d['p99']), (50.5, 95, 99))
        self.assertEqual((d['delta'], d['pairs'], d['loss'], d['notes']), (1, 99, 0, []))

    def test_busybox(self):
        d = ping(reply(0, 5, 'seq') + reply(1, 2, 'seq') + reply(3, 9, 'seq') +
                 '4 packets transmitted, 3 packets received, 25% packet loss')
        self.assertEqual((d['delta'], d['pairs'], d['loss']), (3, 1, 25))
        self.assertIn('100', str(d['notes']))
        self.assertIn('跳跃', str(d['notes']))

    def test_macos(self):
        d = ping(reply(0, '1.3') + reply(1, '2.5') +
                 '3 packets transmitted, 2 packets received, 33.3% packet loss')
        self.assertAlmostEqual(d['median'], 1.9)
        self.assertAlmostEqual(d['loss'], 100/3)

    def test_missing_summary_and_out_of_order(self):
        d = ping(reply(1, 3) + reply(1, 1) + reply(3, 7) + reply(2, 4))
        self.assertEqual(d['n'], 3)
        self.assertIsNone(d['loss'])
        self.assertIsNone(d['delta'])
        for note in ('重复', '乱序', '缺少'):
            self.assertIn(note, str(d['notes']))

    def test_duplicates_and_bounds(self):
        d = ping(reply(1, 1) + reply(1, 2).strip() + ' (DUP!)\n' +
                 reply(2, 1).replace('time=', 'time<') + reply(3, 9) +
                 '3 packets transmitted, 3 received, +1 duplicates, 0% packet loss')
        self.assertEqual((d['n'], d['pairs'], d['median']), (2, 0, 5))
        self.assertIn('上限', str(d['notes']))

    def test_wraparound_and_localized_decimal(self):
        d = ping(reply(65535, '3,0') + reply(0, 2))
        self.assertEqual((d['median'], d['delta']), (2.5, 1))

    def test_multiple_headers_bad_sequences_and_truncation(self):
        for text in (('PING node\n' + reply(1, 2))*2,
                     reply(1, 2) + reply(-1, 2),
                     reply(1, 2) + reply(5, 6) + '2 packets transmitted, 2 received, 0% packet loss'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                ping(text)

    def test_duplicate_summary_without_marker(self):
        d = ping(reply(1, 1) + '1 packet transmitted, 1 received, +1 duplicates, 0% packet loss')
        self.assertIn('重复', str(d['notes']))

    def test_all_lost(self):
        d = ping('4 packets transmitted, 0 received, +2 errors, 100% packet loss')
        self.assertEqual(d['loss'], 100)
        self.assertIsNone(d['median'])

    def test_bad_input(self):
        for data in ('', 'garbage', reply(0, 'nan'), reply(1, -1),
                     reply(1, 2) + '3 packets transmitted, 4 received, 0% packet loss',
                     reply(1, 2) + '3 packets transmitted, 1 received, 0% packet loss',
                     reply(1, 2) + '3 packets transmitted, 3 received, 0% packet loss',
                     '0 packets transmitted, 0 received, 0% packet loss',
                     (reply(1, 2) + '1 packet transmitted, 1 received, 0% packet loss\n')*2):
            with self.subTest(data=data), self.assertRaises(ValueError):
                ping(data)


class IperfTests(unittest.TestCase):
    def test_tcp(self):
        d = iperf(sample('TCP', sum_sent=dict(bits_per_second=1e7, retransmits=0),
                         sum_received=dict(bits_per_second=9e6)))
        for expected in ('10.000 Mbps', '9.000 Mbps', 'TCP 重传 0', 'Wi-Fi MAC'):
            self.assertIn(expected, d)

    def test_missing_retries_and_bidirectional(self):
        end = dict(sum_sent=dict(bits_per_second=1), sum_received=dict(bits_per_second=1))
        self.assertIn("重传 未知", iperf(sample("TCP", **end)))
        with self.assertRaises(ValueError):
            iperf(sample("TCP", sum_sent_bidir_reverse={}, **end))

    def test_udp(self):
        for name in ('sum', 'sum_received'):
            d = iperf(sample('UDP', **{name: dict(packets=100, lost_packets=1,
                                                  lost_percent=1, jitter_ms=0.5)}))
            self.assertIn('0.500 ms', d)
            self.assertIn('1.000%', d)

    def test_bad_input(self):
        for data in ('{}', '[]', '{"error":"failed"}', sample('TCP'),
                     sample('UDP', sum=dict(packets=0, lost_packets=0, lost_percent=0, jitter_ms=5)),
                     sample('TCP', sum_sent=dict(bits_per_second=float('inf')),
                            sum_received=dict(bits_per_second=1)),
                     sample('UDP', sum=dict(packets=100, lost_packets=50, lost_percent=1, jitter_ms=1))):
            with self.subTest(data=data), self.assertRaises(ValueError):
                iperf(data)

    def test_mixed_cli(self):
        with tempfile.TemporaryDirectory(dir='.') as folder:
            a, b = Path(folder)/'a', Path(folder)/'b'
            a.write_text(reply(1, 3), encoding='utf-8')
            b.write_text(reply(1, 8), encoding='utf-8')
            with redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
                self.assertEqual(main([str(a), str(b), '--iperf', str(a)]), 1)
            self.assertIn('3.000 ms', out.getvalue())
            self.assertIn('8.000 ms', out.getvalue())
            self.assertIn('无法分析', err.getvalue())


if __name__ == '__main__':
    unittest.main()
