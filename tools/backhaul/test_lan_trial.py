import argparse, tempfile, unittest, contextlib, io
from pathlib import Path
from unittest import mock
import lan_trial as t

class Trial(unittest.TestCase):
    def test_private_ip(self):
        for host in ['8.8.8.8','127.0.0.1','0.0.0.0','router.local','172.32.0.1','::1']:
            with self.assertRaises(ValueError):
                t.private(host)
        for host in ['192.168.1.20','10.0.0.1','172.31.0.2']:
            self.assertEqual(t.private(host),host)
    def test_rates(self):
        for r in ['0','10001','-5','inf','1G']:
            with self.assertRaises(ValueError): t.rate(r)
        cmd=t.load_args('192.168.1.20',60,'120','down')
        self.assertEqual(cmd[-3:],['-R','-b','120M'])
        cmd=t.load_args('192.168.1.20',60,'max','up')
        self.assertNotIn('-b',cmd)
        self.assertNotIn('-R',cmd)
    def test_whole_trial(self):
        with tempfile.TemporaryDirectory() as d:
            args=argparse.Namespace(server='10.0.0.1',seconds=60,output=Path(d)/'run',up='150',down='max')
            def mock_measure(host,seconds,folder,direction,r):
                value=dict(idle=1,up=6,down=4)[direction]
                return t.stats.ping(f'64 bytes from local: icmp_seq=1 ttl=64 time={value} ms\n1 packets transmitted, 1 received, 0% packet loss'), ''
            with mock.patch.object(t,'one',side_effect=mock_measure),mock.patch.object(t.shutil,'which',return_value='mock'),mock.patch.object(t.time,'sleep'),contextlib.redirect_stdout(io.StringIO()):
                t.run(args)
                with self.assertRaises(FileExistsError):t.run(args)
            report=(args.output/'summary.txt').read_text()
            self.assertIn('+5.000 ms',report)
            self.assertIn('+3.000 ms',report)
