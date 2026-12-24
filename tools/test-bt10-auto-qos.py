#!/usr/bin/env python3
"""Offline controller tests. Fake the clock, bridge, counters, probes and tc.

Run next to test-bt10-affinity.py. Set BT10_ROOTFS and QEMU_ARM for ARM ash.
"""
from pathlib import Path
import runpy
import subprocess
import time
import unittest

fixture = runpy.run_path(str(Path(__file__).with_name("test-bt10-affinity.py")))
Lab, MOCK = fixture["Lab"], fixture["MOCK"]
STATE = "bt10-backhaul-qos"

# 16 s at rest, followed by 100 Mbit/s upstream. Advance the fake monotonic
# clock only inside the traffic generator (sleep or ping), never the watchdog.
ADVANCE = r"""
clock=$(cat clock)
ms=2.000
step=0
if [ "$clock" -ge 118 ] || [ "$CASE" = loaded_only ]; then
    step=25000000
    ms=25.000
    case "$CASE" in
        idle) step=0 ;;
        small) step=3000000 ;;
        variable) [ "$clock" -lt 152 ] || step=15000000 ;;
        downlink) echo $(( $(cat rx) + 20000000 )) > rx ;;
        no_delay) ms=3.000 ;;
        reset) [ "$clock" -ne 150 ] || step=-2000000 ;;
        reboot) [ "$clock" -lt 150 ] || echo 8 > net/wl1/ifindex ;;
    esac
fi
if [ -f active ]; then
    ms=5.000
    step=23000000
    case "$CASE" in
        slower) step=12000000 ;;
        no_gain) ms=23.000 ;;
        loss) exit 1 ;;
        foreign) touch foreign ;;
        stop_nvram) touch disable ;;
        pause) /bin/sleep 0.5 ;;
    esac
fi
echo $(( $(cat tx) + step )) > tx
echo $((clock+2)) > newclock
/bin/mv newclock clock
"""

PING = r"""
echo probe >> calls
""" + ADVANCE + r"""
echo '3 packets transmitted, 3 packets received, 0% packet loss'
min=$ms
if [ "$CASE" = spike ]; then min=2.000; fi
echo "round-trip min/avg/max = $min/$ms/$ms ms"
"""

CONFIG = r"""
        bt10_bh_qos)
            if [ "$CASE" = disabled ] || [ -f disable ] || [ "$(cat clock)" -ge 278 ]; then echo 0
            else echo 1; fi ;;
        amas_ifname)
            case "$CASE" in
                wired) echo eth1 ;;
                pending) ;;
                *) echo wl1 ;;
            esac ;;
        qos_enable) if [ "$CASE" = off ]; then echo 0; else echo 1; fi ;;
        qos_type) case "$CASE" in traditional) echo 0 ;; limiter) echo 2 ;; *) echo 1 ;; esac ;;
        TM_EULA) if [ "$CASE" = eula ]; then echo 1; else echo 0; fi ;;
        qos_obw) if [ "$CASE" = limit ]; then echo 100000; fi ;;
"""

GLOBAL = r"""
        if [ "$#" = 2 ]; then
            echo 'qdisc noqueue 0: dev br0 root refcnt 2'
            echo 'qdisc mq 0: dev eth0 root'
            echo 'qdisc fq 0: dev eth0 parent :1'
            if [ "$CASE" = unrelated ]; then echo 'qdisc htb 1: dev imq0 root'; fi
            if [ -f active ]; then
                echo 'qdisc htb b710: dev wl1 root refcnt 2'
                echo 'qdisc fq_codel b711: dev wl1 parent b710:1'
            elif [ "$CASE" = fq ]; then echo 'qdisc fq 0: dev wl1 root'
            else echo 'qdisc noqueue 0: dev wl1 root'; fi
            exit 0
        fi
"""


class Auto(unittest.TestCase):
    wait_watchdogs = Lab.wait_watchdogs
    invoke = Lab.invoke
    calls = Lab.calls
    arm = Lab.arm
    applets = Lab.applets

    def setUp(self):
        fixture["Lab"].setUp(self)
        script = self.d/"trial.sh"
        source = script.read_text().replace("int($1*10)", "int($1)")
        source = source.replace("/proc/uptime", "clock").replace("/tmp/", "./").replace("/jffs/", "./")
        script.write_text(source)
        (self.d/"net/wl1/statistics/rx_bytes").write_text("0\n")
        (self.d/"rx").symlink_to("net/wl1/statistics/rx_bytes")
        (self.d/"clock").write_text("100\n")
        (self.d/"sleep").unlink()
        delay = '#!/bin/sh\nif [ "$1" != 2 ]; then exec /bin/sleep "$1"; fi\n'
        delay += 'if [ "$CASE" = wait ]; then /bin/sleep 0.03; fi\n' + ADVANCE
        dispatcher = MOCK.replace(MOCK[MOCK.index("        qos_enable)"):MOCK.index("        wl1_vifnames)")], CONFIG)
        dispatcher = dispatcher.replace("        tx=$(cat tx)", GLOBAL + "\n        tx=$(cat tx)")
        dispatcher = dispatcher.replace('elif [ "$CASE" = ingress ]', 'elif [ "$CASE" = fq ]; then echo "qdisc fq 0: root"\n        elif [ "$CASE" = ingress ]')
        dispatcher = dispatcher.replace("10000kbit", "92000kbit")
        for name, s in (("tc", dispatcher), ("nvram", dispatcher), ("sleep", delay),
                        ("ping", "#!/bin/sh\n" + PING),
                        ("pidof", '#!/bin/sh\n[ "$CASE" = service ]\n')):
            (self.d/name).write_text(s)
            (self.d/name).chmod(0o755)

    def run_auto(self, case):
        out = self.invoke(case, "auto", ok=True)
        self.assertFalse((self.d/(STATE+".auto.pid")).exists())
        self.assertFalse((self.d/STATE).exists())
        self.assertFalse((self.d/"active").exists())
        return out

    def test_default_adaptive_inactive(self):
        out = self.run_auto("default")
        self.assertIn("auto trial dev=wl1 idle_ms=2.000 loaded_ms=25.000 rate_kbit=92000", out)
        self.assertGreaterEqual(out.count("auto benefit"), 2)
        self.assertEqual(self.calls().count("qdisc add dev wl1 root"), 1)
        self.assertEqual(self.calls().count("qdisc del dev wl1 root handle b710:"), 1)
        self.assertIn("rate 92000kbit ceil 92000kbit", self.calls())

    def test_default_fq(self):
        self.assertIn("auto benefit", self.run_auto("fq"))

    def test_disabled_global_qos(self):
        self.assertIn("auto benefit", self.run_auto("off"))

    def test_standby_interfaces(self):
        (self.d/"wl").write_text(r"""#!/bin/sh
case "$3" in
    ap) echo 0 ;;
    bssid) [ "$2" = wl1 ] || exit 1; echo 02:11:22:33:44:55 ;;
    status) if [ "$CASE" = unknown ]; then echo 'Unknown'
            else echo 'Not associated. Last associated with test'; fi ;;
    *) exit 1 ;;
esac
""")
        self.run_auto("unknown")
        self.assertEqual(self.calls(), "")
        self.reset()
        self.assertIn("auto benefit", self.run_auto("standby"))

    def test_no_probe(self):
        for case in ("pending", "disabled", "router", "wired", "dpsta", "multi", "wan", "traditional",
                     "limiter", "eula", "limit", "guest", "unrelated", "service", "bridge", "ingress",
                     "conflict", "loaded_only"):
            with self.subTest(case=case):
                self.reset()
                self.run_auto(case)
                self.assertEqual(self.calls(), "")

    def reset(self):
        (self.d/"clock").write_text("100\n")
        (self.d/"calls").write_text("")
        (self.d/"net/wl1/ifindex").write_text("7\n")
        (self.d/"disable").unlink(missing_ok=True)

    def test_no_trial(self):
        for case in ("idle", "small", "downlink", "variable", "no_delay", "spike", "reset", "reboot", "offload"):
            with self.subTest(case=case):
                self.reset()
                self.run_auto(case)
                self.assertNotIn("qdisc", self.calls())
                self.assertLessEqual(self.calls().count("probe"), 3)

    def test_no_benefit_or_fault(self):
        for case in ("slower", "no_gain", "loss", "bypass", "stop_nvram", "roam", "partial"):
            with self.subTest(case=case):
                self.reset()
                self.assertNotIn("auto benefit", self.run_auto(case))
                self.assertEqual(self.calls().count("qdisc add dev wl1 root"), 1)
                self.assertEqual(self.calls().count("qdisc del"), 1)
                self.assertLessEqual(self.calls().count("probe"), 4)
                self.wait_watchdogs()

    def test_disputed_owner(self):
        self.invoke("foreign", "auto")
        self.assertNotIn("qdisc del", self.calls())
        self.assertTrue((self.d/"foreign").exists())

    def test_ingress_survives_cleanup_and_retry(self):
        tc = self.d/"tc"
        tc.write_text(tc.read_text().replace("        tx=$(cat tx)", """
        echo 'qdisc clsact ffff: parent ffff:fff1'
        tx=$(cat tx)"""))
        (self.d/"active").touch()
        state = self.d/STATE
        state.write_text("1234.56 wl1 7 noqueue\n")
        idx = self.d/"net/wl1/ifindex"
        idx.unlink()
        self.invoke("", "shutdown")
        self.assertTrue(state.is_file())
        self.assertEqual(self.calls(), "")
        idx.write_text("7\n")
        self.invoke("", "shutdown", ok=True)
        self.assertFalse(state.exists())
        self.assertEqual(self.calls(), "qdisc del dev wl1 root handle b710:\n")

    def test_stale_pid(self):
        p = self.start("wait")
        p.kill()
        p.wait()
        self.assertIn("auto=stopped", self.invoke("", "status", ok=True))

    def start(self, case, *extra):
        p = subprocess.Popen(["/bin/sh", "trial.sh", "auto", *extra], cwd=self.d,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env=dict(self.env, CASE=case))
        self.addCleanup(self.reap, p)
        for _ in range(250):
            if (self.d/("ready" if case == "pause" else STATE+".auto.pid")).exists():
                return p
            time.sleep(.01)
        self.fail((case, p.poll(), self.calls()))

    @staticmethod
    def reap(p):
        if p.poll() is None:
            p.kill()
            p.wait()

    def test_shutdown_restart(self):
        p = self.start("wait")
        self.assertIn(f"auto=running pid={p.pid}", self.invoke("", "status", ok=True))
        self.invoke("", "auto", ok=True)
        self.assertIn("already running", self.invoke("", "auto", "--resume"))
        self.invoke("", *fixture["TRIAL"])
        self.assertIn(f"pid={p.pid}", self.invoke("", "status", ok=True))
        self.invoke("", "shutdown", ok=True)
        p.wait(timeout=2)
        self.assertNotIn("paused", self.invoke("", "status", ok=True))
        p = self.start("wait")
        self.invoke("", "shutdown", ok=True)
        self.assertEqual(p.wait(timeout=2), 0)

    def test_stop_resume(self):
        p = self.start("pause")
        self.invoke("", "stop", ok=True)
        self.assertIsNotNone(p.poll())
        p.wait(timeout=2)
        self.assertFalse((self.d/"active").exists())
        self.assertIn("auto=paused", self.invoke("", "status", ok=True))
        before = self.calls()
        self.run_auto("default")
        self.assertEqual(before, self.calls())
        self.reset()
        self.invoke("idle", "auto", "--resume", ok=True)
        self.assertEqual(self.calls(), "probe\n")
        self.assertNotIn("paused", self.invoke("", "status", ok=True))

    @unittest.skipUnless(fixture["HAVE_ARM"], "set QEMU_ARM and BT10_ROOTFS")
    def test_arm_auto(self):
        self.applets("awk", "flock", "kill", "echo", "printf")
        p = subprocess.run(self.arm()+["sh", "trial.sh", "auto"], cwd=self.d, timeout=55,
                           env=dict(self.env, CASE="stop_nvram"), text=True, capture_output=True)
        self.assertEqual(p.returncode, 0, (p.stdout, p.stderr, self.calls()))
        self.assertIn("auto trial dev=wl1", p.stdout, (p.stdout, p.stderr, self.calls()))
        self.assertEqual(self.calls().count("qdisc del"), 1)


del Lab  # Only collect this module's tests.

if __name__ == "__main__":
    unittest.main(verbosity=2)
