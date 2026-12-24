#!/usr/bin/env python3
"""Run the real supervisor and its foreground worker with private fixtures."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import time
import unittest

tools = Path(__file__).resolve().parent
rc = tools.parent / 'asuswrt/release/src/router/rc'


class Auto(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        for dev in ['wl0', 'wl1', 'wds0.1']:
            (self.d/'net'/dev/'statistics').mkdir(parents=True)
        self.env = dict(os.environ, PATH=str(self.d)+':'+os.environ['PATH'])
        self.runner = shlex.split(os.getenv('RUNNER', ''))
        subprocess.run(shlex.split(os.getenv('CC', 'cc')) + [
            '-std=gnu99', '-O2', '-Wall', '-Wextra', '-Werror', str(tools/'test-bt10-bhd.c'),
            str(rc/'bt10_bh_control.c'), '-o', 'worker'], cwd=self.d, check=True)
        start = (tools/'bt10-backhaul-qos.sh').read_text().replace(
            '/var/run/bt10-backhaul-qos', 'state').replace('/usr/sbin/bt10-bhd','./worker')
        (self.d/'control').write_text(start)
        nvram = self.d/'nvram'
        nvram.write_text('#!/bin/sh\ncase "$2" in productid) echo BT10;; *) echo 1;; esac\n')
        nvram.chmod(0o755)

    def run_ctl(self, *args, check=True):
        return subprocess.run(['/bin/sh','control',*args], cwd=self.d, env=self.env,
                              capture_output=True, timeout=10, text=True, check=check)

    def start(self, *args):
        p = subprocess.Popen(['/bin/sh','control','auto',*args], cwd=self.d, env=self.env)
        self.addCleanup(self.reap,p)
        for _ in range(200):
            if (self.d/'state.status').exists() and not (self.d/'orphan').exists():
                status = self.run_ctl('status').stdout
                self.assertIn(f'auto=running pid={p.pid}',status)
                self.assertIn('ports=0',status)
                return p
            time.sleep(.02)
        self.fail(f'No heartbeat, status {p.poll()}')

    @staticmethod
    def reap(p):
        if p.poll() is None:
            p.kill()
            p.wait()

    def test_data_plane(self):
        subprocess.run(self.runner+['./worker'], cwd=self.d, env=self.env, check=True, timeout=15)
        self.assertNotEqual(subprocess.run(self.runner+['./worker','run'],
                                          cwd=self.d,env=self.env,timeout=10).returncode,0)

    def test_lease_watchdog_stop_and_restart(self):
        if self.runner:
            self.skipTest('shell exec lifecycle runs natively')
        p = self.start()
        self.run_ctl('auto')
        self.assertNotEqual(self.run_ctl('auto','--resume',check=False).returncode,0)
        self.assertNotEqual(self.run_ctl('trial','wl0','4000','30','--apply',check=False).returncode,0)
        p.kill()
        p.wait()
        self.assertIn('auto=stopped',self.run_ctl('status').stdout)
        (self.d/'orphan').touch()
        self.assertIn('cleanup=pending',self.run_ctl('status').stdout)
        self.run_ctl('recover')
        self.assertFalse((self.d/'orphan').exists())
        self.assertFalse((self.d/'state.recover').exists())
        (self.d/'orphan').touch()
        p = self.start()
        self.run_ctl('shutdown')
        self.assertEqual(p.wait(5),0)
        self.assertFalse((self.d/'state.paused').exists())
        p = self.start()
        self.run_ctl('stop')
        self.assertEqual(p.wait(5),0)
        self.run_ctl('auto')
        self.assertIn('auto=paused',self.run_ctl('status').stdout)
        p = self.start('--resume')
        (self.d/'disabled').touch()
        self.assertEqual(p.wait(5),0)
        self.assertIn('auto=stopped',self.run_ctl('status').stdout)
        (self.d/'state.suspend').touch()
        self.run_ctl('auto')
        self.assertFalse((self.d/'state.auto.pid').exists())


if __name__ == '__main__':
    unittest.main()
