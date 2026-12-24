import io
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from link_stats import analyze, main, report


HEADER = ('epoch_s,chan,tx_pkts_total,tx_pkts_retries,tx_pkts_retry_exhausted,'
          'tx_pkts_retried,status\n')


def run(*rows, gap=8):
    return analyze(io.StringIO(HEADER + '\n'.join(rows) + '\n'), gap)


class LinkTests(unittest.TestCase):
    def test_weighted_above_thousand(self):
        channels, excluded = run('1,6g37/320-1,10,30,5,4,ok',
                                 '6,6g37/320-1,12,37,6,5,ok',
                                 '11,6g37/320-1,20,45,8,10,ok')
        s = channels['6g37/320-1']
        self.assertEqual((s.windows, s.success, s.retries, s.rate), (2, 10, 15, 1500))
        self.assertEqual((s.exhausted, s.retried), (3, 6))
        self.assertFalse(excluded)

    def test_channel_change(self):
        channels, excluded = run('1,36/80,1,0,0,0,ok', '6,36/80,2,0,0,0,ok',
                                 '11,40,50,8,3,4,ok', '16,40,60,10,4,6,ok',
                                 '21,36/80,200,100,6,8,ok')
        self.assertEqual((channels['36/80'].rate, channels['40'].rate), (0, 200))
        self.assertEqual(excluded, {'切换信道': 2})

    def test_failed_only_separate(self):
        channels, excluded = run('1,5g44,10,2,1,0,ok', '6,5g44,10,10,3,1,ok',
                                 '11,5g44,15,11,4,2,ok')
        s = channels['5g44']
        self.assertEqual((s.failed_windows, s.failed_frames), (1, 2))
        self.assertEqual((s.rate, s.exhausted, s.retried), (200, 1, 1))
        self.assertEqual(excluded, {'无成功帧': 1})
        self.assertIn('告警', '\n'.join(report(channels, excluded)))

    def test_missing_or_bad_middle_row(self):
        for mid in ('', 'garbage', '6,36,,,,,ambiguous', '6,36,2,0,,,partial',
                    '6,36,2,0,0,0,unknown', '6,36,2,-1,0,0,ok',
                    '6,36,2,4294967296,0,0,ok', '6,36,2,1,0,0.5,ok',
                    '6,36,2,1,0,,ok', '6,36,2,1,0,1,ok,extra'):
            with self.subTest(mid=mid):
                channels, excluded = run('1,36,1,0,0,0,ok', mid, '8,36,8,1,1,5,ok')
                self.assertIsNone(channels['36'].rate)
                self.assertEqual(sum(excluded.values()), 2)

    def test_all_counters_must_not_decrease(self):
        for counts in ('1,3,3,3', '3,1,3,3', '3,3,1,3', '3,3,3,1'):
            channels, excluded = run('1,36,2,2,2,2,ok', f'6,36,{counts},ok')
            self.assertEqual(excluded, {'计数回退': 1})
            self.assertIsNone(channels['36'].rate)

    def test_time_and_gap(self):
        samples = ('10,44,1,0,0,0,ok', '10,44,2,0,0,0,ok',
                   '8,44,3,0,0,0,ok', '18,44,4,1,0,0,ok')
        self.assertEqual(run(*samples)[1], {'时间未递增': 2, '间隔过长': 1})
        self.assertEqual(run(*samples, gap=10)[0]['44'].rate, 1000)

    def test_no_denominator(self):
        for rows in [('1,36,1,0,0,0,ok',), ('1,36,1,0,0,0,ok', '6,36,1,4,2,0,ok'),
                     ('1,,,,,,chan_missing+sta_missing',)]:
            text = '\n'.join(report(*run(*rows)))
            self.assertIn('未知', text)
            self.assertNotIn('0.000', text)

    def test_ambiguous_file(self):
        for csv in ('', 'wrong\n', HEADER, HEADER + HEADER, HEADER + '1,36,"1\n2",0,0,0,ok\n'):
            with self.assertRaises(ValueError):
                analyze(io.StringIO(csv))

    def test_two_files_cli(self):
        data = [io.StringIO(HEADER + f'0,36,0,0,0,0,ok\n10,36,10,{r},0,0,ok\n') for r in (2, 4)]
        with patch('pathlib.Path.is_file', return_value=True), patch('pathlib.Path.open', side_effect=data), \
                redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(['--max-gap', '11', 'a.csv', 'b.csv']), 0)
        self.assertIn('200.000', out.getvalue())
        self.assertIn('400.000', out.getvalue())


if __name__ == '__main__':
    unittest.main()
