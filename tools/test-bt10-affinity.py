#!/usr/bin/env python3
"""Offline IRQ and backhaul queue tests. All network and radio commands are mocks.

Set BT10_ROOTFS and QEMU_ARM to additionally exercise the firmware's BusyBox.
"""
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
AFF = ROOT / "asuswrt/release/src-rt-5.04behnd.4916/router-sysdep/wlan/scripts/wlinc.sh"
QOS = ROOT / "tools/bt10-backhaul-qos.sh"
FS = Path(os.getenv("BT10_ROOTFS", os.getenv("ROOTFS", "")))
ARM = os.getenv("QEMU_ARM", shutil.which("qemu-arm") or "qemu-arm")
BOX = FS / "bin/busybox"
HAVE_ARM = bool(os.getenv("BT10_ROOTFS") or os.getenv("ROOTFS")) and Path(ARM).is_file() and BOX.is_file()
TRIAL = ["trial", "wl1", "10000", "15", "--apply"]

# Only these commands are visible to the script besides the listed host utilities.
MOCK = r"""#!/bin/sh
case "${0##*/}" in
nvram)
    case "$2" in
        productid) echo BT10 ;;
        re_mode) if [ "$CASE" = router ]; then echo 0; else echo 1; fi ;;
        sta_ifnames) echo 'wl0 wl1 wl2' ;;
        sta_phy_ifnames) if [ "$CASE" = dpsta ]; then echo dpsta; else echo 'wl0 wl1 wl2'; fi ;;
        qos_enable) if [ "$CASE" = qos ]; then echo 1; else echo 0; fi ;;
        mld_enable) if [ "$CASE" = mlo2 ] || [ "$CASE" = case_dup ] || [ "$CASE" = apsta_assoc ]; then echo 1; else echo 0; fi ;;
        wl1_vifnames) echo wl1.1 ;;
        wl1.1_bw_enabled) if [ "$CASE" = guest ]; then echo 1; else echo 0; fi ;;
    esac ;;
wl)
    echo "wl $*" >> wl_calls
    if [ "$3" = -C ] || [ "$4" = -C ]; then exit 99; fi
    case "$3" in
        ap)
            if [ "$2" = wl1 ] || [ "$CASE" = multi ] || [ "$CASE" = case_dup ]; then echo 0
            elif [ "$CASE" = mlo2 ] && [ "$2" = wl0 ]; then echo 0
            else echo 1; fi ;;
        bssid)
            if [ "$CASE" = roam ] && [ -f active ]; then echo 02:11:22:33:44:56
            elif [ "$CASE" = mlo2 ] && [ "$2" = wl0 ]; then echo 02:11:22:33:44:50
            elif [ "$CASE" = multi ] && [ "$2" = wl0 ]; then echo 02:11:22:33:44:55
            elif [ "$CASE" = case_dup ] && [ "$2" = wl0 ]; then echo 02:aa:bb:cc:dd:ee
            elif [ "$CASE" = case_dup ] && [ "$2" = wl1 ]; then echo 02:AA:BB:CC:DD:EE
            elif [ "$CASE" = ap_managed ] && [ "$2" = wl2 ]; then echo 02:42:1a:aa:bb:cc
            elif [ "$CASE" = ap_managed ] && [ "$2" = wl0 ]; then echo 02:42:1a:aa:bb:00
            elif [ "$CASE" = apsta_assoc ] && [ "$2" = wl0 ]; then echo 02:11:22:33:44:50
            elif [ "$CASE" = apsta_assoc ] && [ "$2" = wl2 ]; then echo 02:42:1a:aa:bb:cc
            elif [ "$CASE" = apsta_unassoc ] && [ "$2" = wl0 ]; then echo 00:00:00:00:00:00
            elif [ "$CASE" = apsta_unassoc ] && [ "$2" = wl2 ]; then echo 02:42:1a:aa:bb:cc
            elif [ "$CASE" = bssid_garbage ] && [ "$2" = wl2 ]; then echo "bogus not-a-mac"
            elif [ "$CASE" = bssid_multiline ] && [ "$2" = wl2 ]; then printf '02:42:1A:AA:BB:CC\n02:42:1A:AA:BB:DD\n'
            elif [ "$CASE" = status_fail ] && [ "$2" = wl2 ]; then exit 1
            elif [ "$CASE" = ssid_not_assoc_ap ] && [ "$2" = wl2 ]; then exit 1
            elif [ "$CASE" = ssid_not_assoc_ambig ] && [ "$2" = wl2 ]; then exit 1
            elif [ "$CASE" = self_fail_fwd2 ] && [ "$2" = wl0 ]; then echo 02:11:22:33:44:50
            elif [ "$2" = wl0 ]; then echo 02:42:1A:AA:BB:00
            elif [ "$2" = wl2 ]; then echo 02:42:1A:AA:BB:CC
            else echo 02:11:22:33:44:55; fi ;;
        cur_etheraddr)
            if [ "$CASE" = self_fail_fwd2 ] && [ "$2" = wl0 ]; then exit 1; fi
            if [ "$CASE" = self_multiline ] && [ "$2" = wl2 ]; then
                printf 'cur_etheraddr 02:42:1A:AA:BB:CC\ncur_etheraddr 02:42:1A:AA:BB:DD\n'
                exit 0
            fi
            case "$2" in
                wl0) echo "cur_etheraddr 02:42:1A:AA:BB:00" ;;
                wl1) echo "cur_etheraddr 02:42:1A:AA:BB:11" ;;
                wl2) echo "cur_etheraddr 02:42:1A:AA:BB:CC" ;;
                *) exit 1 ;;
            esac ;;
        status)
            if [ "$CASE" = status_fail ] && [ "$2" = wl2 ]; then exit 1
            elif [ "$CASE" = ap_managed ] && [ "$2" = wl2 ]; then
                printf 'SSID: "BT10"\nMode: Managed\tRSSI: 0 dBm\nBSSID: 02:42:1A:AA:BB:CC\n'
            elif [ "$CASE" = ssid_not_assoc_ap ] && [ "$2" = wl2 ]; then
                printf 'SSID: "Not associated."\nMode: Managed\tRSSI: 0 dBm\nBSSID: 02:42:1A:AA:BB:CC\tCapability: ESS\n'
            elif [ "$CASE" = ssid_not_assoc_ambig ] && [ "$2" = wl2 ]; then
                printf 'SSID: "Not associated."\nMode: Managed\tRSSI: -45 dBm\n'
            elif [ "$CASE" = apsta_unassoc ] && [ "$2" = wl0 ]; then
                echo "Not associated."
            else
                printf 'SSID: "BT10"\nMode: Managed\tRSSI: -45 dBm\n'
            fi ;;
        *) exit 1 ;;
    esac ;;
ip)
    if [ "$CASE" = wan ]; then echo 'default via 203.0.113.1 dev br0'
    else echo 'default via 192.168.50.1 dev br0'; fi ;;
ping)
    echo probe >> calls
    /bin/sleep 0.22
    ms=2.0
    step=1000000
    if [ -f active ]; then
        case "$CASE" in
            loss) exit 1 ;;
            delay) ms=50.0 ;;
            slow) step=100000 ;;
            foreign) touch foreign ;;
            stall) /bin/sleep 2 ;;
        esac
    fi
    [ "$CASE" != idle ] || step=0
    echo $(( $(cat tx) + step )) > tx
    echo '3 packets transmitted, 3 packets received, 0% packet loss'
    echo "round-trip min/avg/max = 1.000/$ms/80.000 ms" ;;
tc)
    stats=0
    if [ "$1" = -s ]; then stats=1; shift; fi
    if [ "$1 $2" = 'qdisc show' ]; then
        tx=$(cat tx)
        if [ "$4" = br0 ]; then
            if [ "$CASE" = bridge ]; then echo 'qdisc htb 1: root'
            else echo 'qdisc noqueue 0: root refcnt 2'; fi
        elif [ -f foreign ]; then echo 'qdisc htb 10: root'
        elif [ -f active ]; then
            echo 'qdisc htb b710: root refcnt 2'
            echo 'qdisc fq_codel b711: parent b710:1 limit 10240p'
            [ "$CASE" != bypass ] || tx=0
        elif [ "$CASE" = conflict ]; then echo 'qdisc htb b710: root'
        elif [ "$CASE" = ingress ]; then echo 'qdisc fq 0: root'; echo 'qdisc clsact ffff:'
        elif [ "$CASE" = offload ]; then echo 'qdisc fq 0: root'; tx=0
        elif [ "$CASE" = fq_codel_root ]; then echo 'qdisc fq_codel 0: root'
        elif [ "$CASE" = pfifo_root ]; then echo 'qdisc pfifo_fast 0: root'
        else echo 'qdisc noqueue 0: root'; tx=0; fi
        if [ "$stats" = 1 ]; then echo " Sent $tx bytes 100 pkt (dropped 0, overlimits 0 requeues 0)"; fi
        exit 0
    fi
    echo "$*" >> calls
    case "$*" in
        "qdisc add dev wl1 root handle b710: htb default 1") [ "$CASE" != race ] || exit 1; touch active ;;
        "class add dev wl1 parent b710: classid b710:1 htb rate 10000kbit ceil 10000kbit quantum 1514") [ "$CASE" != partial ] ;;
        "class add dev wl1 parent b710: classid b710:1 htb rate 10000000kbit ceil 10000000kbit quantum 1514") : ;;
        "qdisc add dev wl1 parent b710:1 handle b711: fq_codel") touch ready ;;
        "qdisc del dev wl1 root handle b710:") rm -f active ;;
        *) exit 1 ;;
    esac ;;
*) exit 1 ;;
esac
"""

class Lab(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        for app in ("awk", "cat", "cp", "echo", "flock", "grep", "kill", "mv", "rm", "touch", "sleep", "printf", "["):
            (self.d/app).symlink_to(shutil.which(app))
        for app in ("nvram", "ip", "ping", "tc", "wl"):
            (self.d/app).write_text(MOCK)
            (self.d/app).chmod(0o755)
        (self.d/"calls").touch()
        self.env = dict(os.environ, PATH=str(self.d))
        for name, val in (("net/br0/brif/wl1/state", "3"), ("net/wl1/ifindex", "7"),
                          ("net/wl1/statistics/tx_bytes", "5000000000")):
            p = self.d / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(val+"\n")
        (self.d/"tx").symlink_to("net/wl1/statistics/tx_bytes")
        # Speed up only the clock and sleeps. No device /sys or /var paths.
        s = QOS.read_text().replace("/sys/class/net", "./net").replace("/var/run/", "./")
        s = s.replace("int($1)", "int($1*10)").replace("sleep 1", "sleep 0.1")
        # The independent timeout guard may outlive the foreground script.
        # Wait for its last lock acquisition before removing the mock filesystem.
        s = s.replace("watch=$!", 'watch=$!\necho "$watch" >> watchdogs')
        (self.d/"trial.sh").write_text(s)
        self.addCleanup(self.wait_watchdogs)

    def wait_watchdogs(self):
        record = self.d/"watchdogs"
        if not record.exists():
            return
        for pid in record.read_text().splitlines():
            self.assertTrue(pid.isdecimal())
            stat = Path("/proc")/pid/"stat"
            for _ in range(150):
                try:
                    if stat.read_text().rsplit(")", 1)[1].strip().startswith("Z"):
                        break
                except (FileNotFoundError, ProcessLookupError):
                    break
                time.sleep(.02)
            else:
                self.fail("timeout guard still running: " + pid)

    def calls(self):
        return (self.d/"calls").read_text()

    def invoke(self, case, *args, ok=False):
        p = subprocess.run(["/bin/sh", "trial.sh", *args], cwd=self.d, timeout=9,
                           env=dict(self.env, CASE=case), text=True, capture_output=True)
        self.assertEqual(p.returncode == 0, ok, (case, args, p.stdout, p.stderr, self.calls()))
        return p.stdout+p.stderr

    def test_passive_and_invalid(self):
        self.invoke("", ok=True)
        self.invoke("", "monitor", "wl1", "1")
        sleeper=self.d/"sleep"
        sleeper.unlink()
        sleeper.write_text("#!/bin/sh\n/bin/sleep 0.15\necho 5001000000 > tx\n")
        sleeper.chmod(0o755)
        self.assertIn("tx_bytes=1000000", self.invoke("", "monitor", "wl1", "1", ok=True))
        self.invoke("", *TRIAL[:-1])
        for bad in ("br0", "eth0", "wl1.1", "wl0;"):
            self.invoke("", "trial", bad, *TRIAL[2:])
        for bad in ("-1", "08", "3.1", "999", "10000001", "1234567891234"):
            self.invoke("", "trial", "wl1", bad, *TRIAL[3:])
        self.assertEqual(self.calls(), "")

    def test_10g(self):
        self.assertIn("RTT regression", self.invoke("delay", *TRIAL[:2], "10000000", *TRIAL[3:]))
        self.assertIn("rate 10000000kbit ceil 10000000kbit", self.calls())
        self.assertEqual(self.calls().count("qdisc del"), 1)

    def test_conflicts(self):
        for case in ("router", "dpsta", "qos", "guest", "bridge", "multi", "conflict", "ingress",
                     "wan", "idle", "offload"):
            self.invoke(case, *TRIAL)
        self.assertNotIn("qdisc", self.calls())

    def test_abort(self):
        for case, reason in (("partial", "cannot install"), ("loss", "packet loss"),
                             ("delay", "RTT regression"), ("bypass", "qdisc bypass"),
                             ("slow", "throughput drop"), ("roam", "role, gateway")):
            with self.subTest(case=case):
                (self.d/"calls").write_text("")
                self.assertIn(reason, self.invoke(case, *TRIAL))
                self.assertEqual(self.calls().count("qdisc del dev wl1 root handle b710:"), 1)
                self.assertFalse((self.d/"active").exists())

    def test_no_foreign_delete(self):
        self.invoke("race", *TRIAL)
        self.invoke("foreign", *TRIAL)
        self.assertNotIn("qdisc del", self.calls())

    def test_timeout(self):
        out = self.invoke("", *TRIAL, ok=True)
        self.assertIn("Trial active", out)
        self.assertIn("avg_ms=", out)
        self.assertEqual(self.calls().count("qdisc del"), 1)
        self.assertFalse((self.d/"active").exists())

    def test_fq_codel_and_pfifo_root_plain(self):
        for case, want in (("fq_codel_root", "qdisc=fq_codel"), ("pfifo_root", "qdisc=pfifo_fast")):
            with self.subTest(case=case):
                (self.d/"calls").write_text("")
                out = self.invoke(case, *TRIAL, ok=True)
                self.assertIn(want, out)
                self.assertIn("Trial active", out)
                self.assertEqual(self.calls().count("qdisc del"), 1)
                self.assertFalse((self.d/"active").exists())

    def test_mlo_multilink(self):
        # 2-link MLO (mld_enable=1): wl1 forwarding + wl0 non-forwarding aux with distinct BSSID
        (self.d/"net/wl0/ifindex").parent.mkdir(parents=True, exist_ok=True)
        (self.d/"net/wl0/ifindex").write_text("6\n")
        (self.d/"calls").write_text("")
        out = self.invoke("mlo2", *TRIAL, ok=True)
        self.assertIn("Trial active", out)
        self.assertEqual(self.calls().count("qdisc del"), 1)

    def test_bss_ap_mode_and_bssid_case(self):
        # Pure AP wl2 reporting BSSID==cur_etheraddr must be classified as AP (1),
        # and wl must ONLY call read-only `wl -i wl2 ap` (never `-C 0 ap` or `ap -C 0`).
        (self.d/"wl_calls").write_text("")
        out = self.invoke("ap_managed", *TRIAL, ok=True)
        self.assertIn("Trial active", out)
        wl_log = (self.d/"wl_calls").read_text()
        self.assertIn("wl -i wl2 ap", wl_log)
        self.assertNotIn(" -C ", wl_log)
        # APSTA associated STA (ap==1, bssid!=cur_etheraddr) classified as STA (0) -> works in 2-link MLO
        (self.d/"net/wl0/ifindex").parent.mkdir(parents=True, exist_ok=True)
        (self.d/"net/wl0/ifindex").write_text("6\n")
        out = self.invoke("apsta_assoc", *TRIAL, ok=True)
        self.assertIn("Trial active", out)
        # APSTA unassociated STA (ap==1, bssid==00:00:00:00:00:00 + "Not associated.") -> skipped cleanly
        out = self.invoke("apsta_unassoc", *TRIAL, ok=True)
        self.assertIn("Trial active", out)
        # Pure AP whose SSID literally contains "Not associated." + BSSID==self -> classified as AP (1)
        out = self.invoke("ssid_not_assoc_ap", *TRIAL, ok=True)
        self.assertIn("Trial active", out)
        # Fail-closed checks: SSID "Not associated." without matching BSSID==self -> rejected
        self.invoke("ssid_not_assoc_ambig", *TRIAL, ok=False)
        # Fail-closed checks: garbage bssid, status failure, multi-line bssid/cur_etheraddr -> rejected
        for fail_case in ("bssid_garbage", "status_fail", "bssid_multiline", "self_multiline"):
            with self.subTest(case=fail_case):
                self.invoke(fail_case, *TRIAL, ok=False)
        # Fail-closed check: cur_etheraddr failure on a 2nd forwarding STA (wl0) MUST NOT skip wl0!
        p_wl0_state = self.d / "net/br0/brif/wl0/state"
        p_wl0_state.parent.mkdir(parents=True, exist_ok=True)
        p_wl0_state.write_text("3\n")
        self.invoke("self_fail_fwd2", *TRIAL, ok=False)
        p_wl0_state.unlink()
        # Case-insensitive duplicate BSSID across STAs in role() must be rejected
        self.invoke("case_dup", *TRIAL, ok=False)

    def start_stalled(self):
        p = subprocess.Popen(["/bin/sh", "trial.sh", *TRIAL], cwd=self.d,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             env=dict(self.env, CASE="stall"))
        for _ in range(80):
            if (self.d/"ready").exists():
                return p
            time.sleep(0.025)
        p.kill()
        p.wait()
        self.fail("did not start")

    def test_watchdog(self):
        p = self.start_stalled()
        p.kill()
        p.wait()
        for _ in range(80):
            if not (self.d/"active").exists():
                break
            time.sleep(0.025)
        self.assertFalse((self.d/"active").exists())

    def test_stop(self):
        p = self.start_stalled()
        self.invoke("", *TRIAL)
        self.assertEqual(self.calls().count("qdisc add dev wl1 root"), 1)
        self.invoke("", "stop", ok=True)
        p.wait(timeout=5)
        self.invoke("", "stop", ok=True)
        self.assertFalse((self.d/"active").exists())
        self.assertEqual(self.calls().count("qdisc del"), 1)

    def arm(self):
        self.env["LD_LIBRARY_PATH"] = os.getenv("QEMU_LIBS", os.getenv("LD_LIBRARY_PATH", ""))
        return [ARM, "-L", str(FS), "-E", f"LD_LIBRARY_PATH={FS}/lib:{FS}/usr/lib", str(BOX)]

    def applets(self, *names):
        for name in names:
            shim=self.d/name
            shim.unlink()
            shim.write_text("#!/bin/sh\nexec "+shlex.join(self.arm()+[name])+' "$@"\n')
            shim.chmod(0o755)

    @unittest.skipUnless(HAVE_ARM, "set QEMU_ARM and BT10_ROOTFS")
    def test_arm_trial(self):
        self.applets("awk", "flock", "kill", "[", "echo", "printf")
        trial = self.d/"trial.sh"
        trial.write_text(trial.read_text().replace("int($1*10)", "int($1)"))
        ping = self.d/"ping"
        ping.write_text(ping.read_text().replace("sleep 0.22", "sleep 1").replace(
            "step=1000000", "step=1250000000"))
        self.check_arm_trial(TRIAL)
        (self.d/"calls").write_text("")
        self.check_arm_trial([*TRIAL[:2], "10000000", *TRIAL[3:]])
        self.assertIn("rate 10000000kbit ceil 10000000kbit", self.calls())

    def check_arm_trial(self, args):
        p = subprocess.run(self.arm()+["sh", "trial.sh", *args], cwd=self.d, timeout=25,
                           env=dict(self.env, CASE="delay"), text=True, capture_output=True)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("tx_bytes=1250000000", p.stderr)
        self.assertIn("RTT regression", p.stderr, (p.stdout, p.stderr, self.calls()))
        self.assertEqual(self.calls().count("qdisc del"), 1)

    @unittest.skipUnless(HAVE_ARM, "set QEMU_ARM and BT10_ROOTFS")
    def test_arm_syntax(self):
        for path in (AFF, QOS):
            subprocess.run(self.arm()+["sh", "-n", str(path)], env=self.env, check=True)

    def interrupts(self, arm=False):
        aff_path = (FS / "bin/wlinc.sh") if (arm and (FS / "bin/wlinc.sh").is_file()) else AFF
        aff = aff_path.read_text()
        names = ("isDHDRadio", "getStrByPos", "getPidByName",
                 "get_interrupt_nv_name", "get_interrupt_name", "get_process_name",
                 "bt10_radio_cpu", "getIntrNum", "bt10_irq_equal",
                 "setIntrAffinity", "set_xBow_socket_affinity", "extra_cpu_for_xBow",
                 "bt10_set_wifi_rps", "bt10_set_cfs_nice", "set_default_affinity_priority_xBow")
        script = "\n".join(re.search(r"^"+fn+r"\(\)\s*\{.*?^\}", aff, re.M|re.S).group()
                           for fn in names).replace("/proc/", "./").replace("/sys/class/net", "./net")
        script += r"""
WL_AFFINITY_MODEL=BT10
WL_INTF_LIST="0 1 2"
NUM_PROCESSOR=4
WLDRV_PROC_LIST=""
PLTDRV_PROC_CPU_LIST=""
PLTDRV_PROC_COMMON_LIST=""
WLDRV_INTR_LIST=""
PROC_LIST_COMMON=""
nvram() { :; }
sleep() { echo wait >> calls; echo ' 37: 0 0 0 100 GICv2 crossbow_socket[1]:37' >> interrupts; }

# Verify 4-core conflict-free CPU index mapping (asus-2026.20):
#   CPU0      -> zero Wi-Fi IRQ (bcmsw_rx / skb_free_task / system)
#   wl0/xbow0 -> CPU1 (mask 2)
#   wl1/xbow1 -> CPU2 (mask 4)
#   wl2/xbow2 -> CPU3 (mask 8)
#   xbow3/4   -> CPU3 (mask 8)
[ "$(bt10_radio_cpu 0)" = 1 ] || exit 10
[ "$(bt10_radio_cpu 1)" = 2 ] || exit 11
[ "$(bt10_radio_cpu 2)" = 3 ] || exit 12
[ "$(bt10_radio_cpu 3)" = 3 ] || exit 13
[ "$(bt10_radio_cpu 4)" = 3 ] || exit 14
[ "$(get_process_name dhd-rxf 0)" = "dhd0_rxf" ] || exit 15

# Verify extra_cpu_for_xBow narrowed to pure CPU2 (4) on BT10
isDHDRadio() { [ "$1" = 0 ] && echo 1 || echo 0; }
getPidByName() {
    case "$1" in
        dhd_rxf) echo 4321 ;;
        *) echo 0 ;;
    esac
}
extra_cpu_for_xBow
[ "$extra_cpu_affinity" = 4 ] && [ "$xbow_fwq_unit" = 1 ] || exit 16

# Verify [2026.21] BT10 4-core keeps 4-core CPU isolation while demoting wl*-kthrd/xbow_fwq
# to CFS nice -12, wl*-scheduler/xbow_stq/dhd*_rxf to -10, wl*-avs to -5 (eliminating RT yield
# throttling), while dhd0_dpc keeps prio 5 and non-BT10 keeps stock RT priorities.
(
    WLDRV_PROC_LIST="dhd wl wl-scheduler wl-avs"
    PLTDRV_PROC_CPU_LIST="xbow_fwq"
    PLTDRV_PROC_COMMON_LIST="xbow_stq"
    getPidByName() {
        case "$1" in
            dhd0_dpc) echo 1100 ;;
            dhd_rxf) echo 4321 ;;
            wl1-kthrd) echo 1101 ;;
            wl2-kthrd) echo 1102 ;;
            wl1-scheduler) echo 1111 ;;
            wl2-scheduler) echo 1112 ;;
            wl1-avs) echo 1121 ;;
            wl2-avs) echo 1122 ;;
            xbow_wlan_0_fwq) echo 1200 ;;
            xbow_wlan_1_fwq) echo 1201 ;;
            xbow_wlan_2_fwq) echo 1202 ;;
            xbow_wlan_0_stq) echo 1300 ;;
            xbow_wlan_1_stq) echo 1301 ;;
            xbow_wlan_2_stq) echo 1302 ;;
            *) echo 0 ;;
        esac
    }
    setProcAffinity() { echo "aff:$2:$3:$4" >> proc_log; }
    setProcPriority() { echo "prio:$2:$3:$4" >> proc_log; }
    chrt() { echo "chrt:$*" >> proc_log; }
    renice() { echo "renice:$*" >> proc_log; }
    set_xBow_socket_affinity() { :; }
    set_default_affinity_priority_xBow
    wait
)
[ "$(cat proc_log)" = "$(printf 'aff:dhd0_dpc:1100:2\nprio:dhd0_dpc:1100:5\naff:dhd_rxf:4321:2\nchrt:-o -p 0 4321\nrenice:-10 -p 4321\naff:xbow_wlan_0_fwq:1200:2\nchrt:-o -p 0 1200\nrenice:-12 -p 1200\naff:xbow_wlan_0_stq:1300:1\nchrt:-o -p 0 1300\nrenice:-10 -p 1300\naff:wl1-kthrd:1101:4\nchrt:-o -p 0 1101\nrenice:-12 -p 1101\naff:wl1-scheduler:1111:4\nchrt:-o -p 0 1111\nrenice:-10 -p 1111\naff:wl1-avs:1121:4\nchrt:-o -p 0 1121\nrenice:-5 -p 1121\naff:xbow_wlan_1_fwq:1201:4\nchrt:-o -p 0 1201\nrenice:-12 -p 1201\naff:xbow_wlan_1_stq:1301:1\nchrt:-o -p 0 1301\nrenice:-10 -p 1301\naff:wl2-kthrd:1102:8\nchrt:-o -p 0 1102\nrenice:-12 -p 1102\naff:wl2-scheduler:1112:8\nchrt:-o -p 0 1112\nrenice:-10 -p 1112\naff:wl2-avs:1122:8\nchrt:-o -p 0 1122\nrenice:-5 -p 1122\naff:xbow_wlan_2_fwq:1202:8\nchrt:-o -p 0 1202\nrenice:-12 -p 1202\naff:xbow_wlan_2_stq:1302:1\nchrt:-o -p 0 1302\nrenice:-10 -p 1302')" ] || exit 17

# Verify non-BT10 keeps priority=5 and skips bt10_set_wifi_rps
(
    WL_AFFINITY_MODEL=OTHER
    WLDRV_PROC_LIST="wl"
    getPidByName() { [ "$1" = "wl1-kthrd" ] && echo 2201 || echo 0; }
    setProcAffinity() { echo "aff:$2:$3:$4" >> proc_other; }
    setProcPriority() { echo "prio:$2:$3:$4" >> proc_other; }
    set_xBow_socket_affinity() { :; }
    set_default_affinity_priority_xBow
    wait
)
[ "$(cat proc_other)" = "$(printf 'aff:wl1-kthrd:2201:4\nprio:wl1-kthrd:2201:5')" ] || exit 60

# Verify [2026.18] bt10_set_wifi_rps clears RPS to 0 for strict whitelist wl[0-2],
# wl[0-2].<digits>, wds[0-2].<digits>[.<digits>] (including multiple rx-* queues)
# to liberate CPU3 while strictly rejecting malformed / oversized / injection names
# (seeded with "8" so untouched bad names prove zero writes!).
[ "$(cat net/wl0/queues/rx-0/rps_cpus)" = "0" ] || exit 61
[ "$(cat net/wl0/queues/rx-1/rps_cpus)" = "0" ] || exit 83
[ "$(cat net/wl0.1/queues/rx-0/rps_cpus)" = "0" ] || exit 62
[ "$(cat net/wds0.1/queues/rx-0/rps_cpus)" = "0" ] || exit 80
[ "$(cat net/wds0.0.1/queues/rx-0/rps_cpus)" = "0" ] || exit 63
[ "$(cat net/wl1/queues/rx-0/rps_cpus)" = "0" ] || exit 64
[ "$(cat net/wl1.1/queues/rx-0/rps_cpus)" = "0" ] || exit 65
[ "$(cat net/wds1.1/queues/rx-0/rps_cpus)" = "0" ] || exit 81
[ "$(cat net/wds1.0.1/queues/rx-0/rps_cpus)" = "0" ] || exit 66
[ "$(cat net/wl2/queues/rx-0/rps_cpus)" = "0" ] || exit 67
[ "$(cat net/wl2.1/queues/rx-0/rps_cpus)" = "0" ] || exit 68
[ "$(cat net/wds2.1/queues/rx-0/rps_cpus)" = "0" ] || exit 82
[ "$(cat net/wds2.0.1/queues/rx-0/rps_cpus)" = "0" ] || exit 69
for bad_dev in eth0 wl3 wl0foo "wl0." "wds0." "wl0.abc" wl00foo wl10 wl00 wds0 wds00 wds10 \
    "wl0.1abc" "wl0..1" "wl0.1.2" "wds0.0." "wds0..1" "wl0.1;touch _pwn" \
    "wl0.111111111111111111111111111111111111111111111111111111111111"; do
    [ "$(cat "net/$bad_dev/queues/rx-0/rps_cpus")" = "8" ] || { echo "UNEXPECTED RPS WRITE on $bad_dev" >&2; exit 70; }
done
[ ! -e "_pwn" ] || exit 71

echo 00000002 > irq/36/effective_affinity
echo 00000004 > irq/37/effective_affinity
echo 00000008 > irq/38/effective_affinity
echo 00000008 > irq/39/effective_affinity
echo 00000008 > irq/40/effective_affinity
set_xBow_socket_affinity || exit 1

# Verify effective_affinity mismatch triggers rollback
echo 00000004 > irq/36/effective_affinity
echo 0000000f > irq/36/smp_affinity
if set_xBow_socket_affinity; then exit 5; fi
[ "$(cat irq/36/smp_affinity)" = 0000000f ] || exit 6
echo 00000002 > irq/36/effective_affinity
set_xBow_socket_affinity || exit 7

bt10_irq_equal 00000a A || exit 8
if bt10_irq_equal 0 0; then exit 9; fi

# [P2-1] :bogus and empty colon suffix must be rejected
if getIntrNum 'crossbow_socket[0]'; then :; else exit 18; fi
cp interrupts interrupts.bak
echo ' 47: 0 0 0 100 GICv2 crossbow_socket[0]:bogus' > interrupts
if getIntrNum 'crossbow_socket[0]'; then exit 19; fi
echo ' 48: 0 0 0 100 GICv2 crossbow_socket[0]:' > interrupts
if getIntrNum 'crossbow_socket[0]'; then exit 20; fi

# [P2-2] POSIX getIntrNum for non-crossbow IRQs: exact match, reject prefix & shared IRQ
cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 50:          0          1          0          0     GICv2  wl0_tx
 51:          0          1          0          0     GICv2  wl0.1
 52:          0          1          0          0     GICv2  wl0:bogus
 53:          0          1          0          0     GICv2  wl0:
 54:          0          1          0          0     GICv2  wl0:54
EOF
[ "$(getIntrNum wl0)" = "54" ] || exit 21
echo ' 55: 0 1 0 0 GICv2 eth0, wl1' >> interrupts
if getIntrNum wl1; then exit 22; fi
echo ' 56: 0 1 0 0 GICv2 wl0' >> interrupts
if getIntrNum wl0; then exit 23; fi

# [R2-P1-1] Real BT10 /proc/interrupts PCIe comma-prefixed IRQ names + parent MSI companion:
# Must hit 8/8 (wl0->2, wl1->4, wl2->1, xbow[0..4]->2,4,1,8,8) + aux wlpcie m2m0/mlc/phy
# and reject foreign shared IRQs, prefix matches, and duplicate parent msi_pcie lines.
cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 36:          0          0          0      12345     GICv2  36 Level     crossbow_socket[0]:36
 37:          0          0          0      12346     GICv2  37 Level     crossbow_socket[1]:37
 38:          0          0          0      23456     GICv2  38 Level     crossbow_socket[2]:38
 39:          0          0          0          0     GICv2  39 Level     crossbow_socket[3]:39
 40:          0          0          0      34567     GICv2  40 Level     crossbow_socket[4]:40
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 62:          0          1          0          0     GICv2 101 Level     wlpcie:0000:01:00.0,wl1
 63:          0          1          0          0     GICv2 102 Level     wlpcie:0001:01:01.0,wl2
 64:          0          1          0          0     GICv2 103 Level     wlpcie:0000:01:00.0,wlan_1_m2m0
 65:          0          1          0          0     GICv2 104 Level     wlpcie:0000:01:00.0,wlan_1_mlc
 66:          0          1          0          0     GICv2 105 Level     wlpcie:0000:01:00.0,wlan_1_phy
 70:          0          1          0          0     GICv2 110 Level     bcm963xx-pcie, msi_pcie:0
 75:          0          1          0          0     GICv2 115 Level     wlpcie:0000:01:00.0, wl0_tx
 76:          0          1          0          0     GICv2 116 Level     wlpcie:0000:01:00.0, wl0.1
 77:          0          1          0          0     GICv2 117 Level     eth0, usb0
EOF
[ "$(getIntrNum wl0)" = "70" ] || exit 30
[ "$(getIntrNum wl0 dhdpcie)" = "70" ] || exit 31
[ "$(getIntrNum wl1)" = "62" ] || exit 32
[ "$(getIntrNum wl2)" = "63" ] || exit 33
[ "$(getIntrNum wlan_1_m2m0)" = "64" ] || exit 34
[ "$(getIntrNum wlan_1_mlc)" = "65" ] || exit 35
[ "$(getIntrNum wlan_1_phy)" = "66" ] || exit 36

# Exercise full 8/8 BT10 affinity pinning (wl0/wl1/wl2 + crossbow_socket[0..4])
for n in 70 62 63 36 37 38 39 40; do
    echo 0000000f > "irq/$n/smp_affinity"
done
echo 00000002 > irq/70/effective_affinity
echo 00000004 > irq/62/effective_affinity
echo 00000008 > irq/63/effective_affinity
(
    WLDRV_INTR_LIST="d11"
    setProcAffinity() { echo "AFF:$*" >> proc_calls; }
    setProcPriority() { echo "PRIO:$*" >> proc_calls; }
    set_default_affinity_priority_xBow
    wait
) || exit 37
[ "$(cat irq/70/smp_affinity)" = "2" ] || exit 38
[ "$(cat irq/62/smp_affinity)" = "4" ] || exit 39
[ "$(cat irq/63/smp_affinity)" = "8" ] || exit 40
[ "$(cat irq/36/smp_affinity)" = "2" ] || exit 41
[ "$(cat irq/37/smp_affinity)" = "4" ] || exit 42
[ "$(cat irq/38/smp_affinity)" = "8" ] || exit 43
[ "$(cat irq/39/smp_affinity)" = "8" ] || exit 44
[ "$(cat irq/40/smp_affinity)" = "8" ] || exit 45
if grep -Fq "PRIO:" proc_calls 2>/dev/null; then
    if grep -Fq "dhd_rxf" proc_calls || grep -Fq "dhd0_rxf" proc_calls; then exit 60; fi
fi

# Also accept pcie_errlog, DT <hex>.pcie, and bcm-pcie companions on parent MSI line
cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     pcie_errlog, msi_pcie:0
EOF
[ "$(getIntrNum wl0)" = "70" ] || exit 46

# [R3-A-P1-1] Real BT10 DT PCIe platform names (fdt_BT10 pcie@0=80080000, pcie@1=80090000) and bcm-pcie
cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     80080000.pcie, msi_pcie:0
EOF
[ "$(getIntrNum wl0)" = "70" ] || exit 52
[ "$(getIntrNum wl0 dhdpcie)" = "70" ] || exit 53

cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     80090000.pcie, msi_pcie:0
EOF
[ "$(getIntrNum wl0)" = "70" ] || exit 54

cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     bcm-pcie, msi_pcie:0
EOF
[ "$(getIntrNum wl0)" = "70" ] || exit 55

# Reject foreign device sharing alongside DT PCIe parent MSI companion
cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     80080000.pcie, msi_pcie:0, eth0
EOF
if getIntrNum wl0; then exit 56; fi

cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     80080000.pcie, msi_pcie:0, wl1
EOF
if getIntrNum wl0; then exit 57; fi

cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     80080000.pcie, msi_pcie:0
 71:          0          1          0          0     GICv2 111 Level     80090000.pcie, msi_pcie:0
EOF
if getIntrNum wl0; then exit 58; fi

# Reject foreign sharing on child PCIe IRQ and on parent MSI IRQ, plus duplicate parent msi_pcie
cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0     GICv2 100 Level     dhdpcie:0002:01:00.0, wl0, eth0
 62:          0          1          0          0     GICv2 101 Level     eth0, wl1
 63:          0          1          0          0     GICv2 102 Level     eth0, wlpcie:0001:01:01.0,wl2
EOF
if getIntrNum wl0; then exit 47; fi
if getIntrNum wl1; then exit 48; fi
if getIntrNum wl2; then exit 49; fi

cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     msi_pcie:0, eth0
EOF
if getIntrNum wl0; then exit 50; fi

cat > interrupts <<'EOF'
           CPU0       CPU1       CPU2       CPU3
 60:          0          1          0          0 msi_pcie:0   0 Edge      dhdpcie:0002:01:00.0, wl0
 70:          0          1          0          0     GICv2 110 Level     bcm963xx-pcie, msi_pcie:0
 71:          0          1          0          0     GICv2 111 Level     pcie_errlog, msi_pcie:0
EOF
if getIntrNum wl0; then exit 51; fi

# [P2-3] Single radio 60s timeout must still pin crossbow_socket[3..4] (GDX on CPU3)
cp interrupts.bak interrupts
grep -v 'crossbow_socket\[1\]' interrupts.bak > interrupts
echo 0000000f > irq/36/smp_affinity
echo 0000000f > irq/38/smp_affinity
echo 0000000f > irq/39/smp_affinity
echo 0000000f > irq/40/smp_affinity
sleep() { :; }
if set_xBow_socket_affinity; then exit 24; fi
[ "$(cat irq/36/smp_affinity)" = "2" ] || exit 25
[ "$(cat irq/38/smp_affinity)" = "8" ] || exit 26
[ "$(cat irq/39/smp_affinity)" = "8" ] || exit 27
[ "$(cat irq/40/smp_affinity)" = "8" ] || exit 28
mv interrupts.bak interrupts

# Duplicate IRQ match and shared IRQ must still be rejected
echo ' 41: 0 0 0 100 GICv2 crossbow_socket[1]:41' >> interrupts
if getIntrNum 'crossbow_socket[1]'; then exit 2; fi
echo ' 42: 0 0 0 100 GICv2 other, crossbow_socket[4]:42' >> interrupts
if getIntrNum 'crossbow_socket[4]'; then exit 4; fi
"""
        for n in (36, 37, 38, 39, 40, 62, 63, 70):
            p = self.d / "irq" / str(n) / "smp_affinity"
            p.parent.mkdir(parents=True)
            p.write_text("8\n")
        for dev in ("wl0", "wl0.1", "wds0.1", "wds0.0.1", "wl1", "wl1.1", "wds1.1", "wds1.0.1",
                    "wl2", "wl2.1", "wds2.1", "wds2.0.1", "eth0", "wl3", "wl0foo",
                    "wl0.", "wds0.", "wl0.abc", "wl00foo", "wl10", "wl00",
                    "wds0", "wds00", "wds10", "wl0.1abc", "wl0..1", "wl0.1.2",
                    "wds0.0.", "wds0..1", "wl0.1;touch _pwn", "wl0." + "1" * 60):
            rp = self.d / "net" / dev / "queues/rx-0/rps_cpus"
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_text("8\n")
        rp1 = self.d / "net" / "wl0" / "queues/rx-1/rps_cpus"
        rp1.parent.mkdir(parents=True, exist_ok=True)
        rp1.write_text("8\n")
        # Real BCM6766 /proc/interrupts format with :<hwirq> suffix from archer_gpl.c
        (self.d / "interrupts").write_text(
            "           CPU0       CPU1       CPU2       CPU3\n"
            " 36:          0          0          0      12345     GICv2  crossbow_socket[0]:36\n"
            " 38:          0          0          0      23456     GICv2  crossbow_socket[2]:38\n"
            " 39:          0          0          0          0     GICv2  crossbow_socket[3]:39\n"
            " 40:          0          0          0      34567     GICv2  crossbow_socket[4]:40\n"
            " 45:          0          0          0          1     GICv2  crossbow_socket0:45\n"
            " 46:          0          0          0          1     GICv2  crossbow_socket[3]x:46\n"
        )
        cmd = ["/bin/sh"]
        if arm:
            cmd = self.arm() + ["sh"]
            self.applets("awk", "[", "echo", "printf", "cp", "mv", "grep")
        p = subprocess.run(cmd + ["-c", script], cwd=self.d, env=self.env, text=True, capture_output=True,
                           timeout=60 if arm else 15)
        self.assertEqual(p.returncode, 0, (p.stdout, p.stderr))
        self.assertEqual(self.calls(), "wait\n")
        masks = [(self.d / "irq" / str(n) / "smp_affinity").read_text().strip() for n in (36, 37, 38, 39, 40)]
        self.assertEqual(masks, ["2", "4", "8", "8", "8"])

    def test_irq(self):
        self.interrupts()

    def test_lan_rps_and_pspretend(self):
        lan = (ROOT / "asuswrt/release/src/router/rc/lan.c").read_text(encoding="latin1")
        self.assertIn('f_write_string("/proc/sys/net/core/netdev_budget", "600", 0, 0);', lan)
        self.assertIn('f_write_string("/proc/sys/net/core/netdev_budget_usecs", "4000", 0, 0);', lan)
        self.assertIn('f_write_string("/proc/sys/net/core/netdev_max_backlog", "4096", 0, 0);', lan)
        self.assertIn('f_write_string("/proc/sys/net/core/default_qdisc", "fq\\n", 0, 0);', lan)
        self.assertIn('f_write_string("/proc/sys/kernel/sched_rt_period_us", "1000000", 0, 0);', lan)
        self.assertIn('f_write_string("/proc/sys/kernel/sched_rt_runtime_us", "950000", 0, 0);', lan)
        self.assertIn("bt10_tune_rt_threads();", lan)
        self.assertNotIn("bt10_tune_sched_rt", lan)
        self.assertNotIn("bt10_graft_if_fq_codel", lan)
        self.assertNotIn("bt10_apply_if_txqlen", lan)
        self.assertEqual(lan.count("bt10_vif_pspretend(ifname, unit, subunit);"), 2)
        self.assertEqual(lan.count("bt10_apply_all_wifi_rps();"), 3)
        self.assertEqual(lan.count("bt10_apply_wifi_rps(interface);"), 1)
        p0 = lan.index("static void bt10_vif_pspretend(")
        p1 = lan.index("\n#endif\n", p0)
        chunk = lan[p0:p1]
        self.assertNotIn("nvram_set", chunk)
        self.assertNotIn("nvram_unset", chunk)
        self.assertNotIn("nvram_commit", chunk)
        chunk_test = chunk.replace("/sys/class/net", "./sysnet")
        code = r'''
#include <assert.h>
#include <dirent.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#define WLC_GET_INSTANCE 14
static int re_mode, radio_off[3], bss_off[3], cur_val[3][16], set_cnt[3][16], get_cnt[3][16];
static const char *primary_mode[3] = {"ap", "ap", "ap"};
static const char *vif_mode[3] = {"ap", "ap", "ap"};
static const char *vif_enabled[3] = {"1", "1", "1"};
static const char *vifs_list[3] = {"wl0.1 wl0.2", "wl1.1", "wl2.1"};
static const char *bh_list = "wl0.2";
static const char *sta_phy = "wl0 wl1 wl2";
static const char *override_key = NULL, *override_val = NULL;
static char *nvram_get(const char *k) {
    if (override_key && !strcmp(k, override_key)) return (char *)override_val;
    if (!strcmp(k, "re_mode")) return re_mode ? "1" : "0";
    if (!strcmp(k, "apg_br0_bh_wlifnames")) return (char *)bh_list;
    if (!strcmp(k, "sta_phy_ifnames")) return (char *)sta_phy;
    for (int u = 0; u < 3; u++) {
        char buf[32];
        snprintf(buf, sizeof(buf), "wl%d_radio", u);
        if (!strcmp(k, buf)) return radio_off[u] ? "0" : "1";
        snprintf(buf, sizeof(buf), "wl%d_bss_enabled", u);
        if (!strcmp(k, buf)) return bss_off[u] ? "0" : "1";
        snprintf(buf, sizeof(buf), "wl%d_mode", u);
        if (!strcmp(k, buf)) return (char *)primary_mode[u];
        snprintf(buf, sizeof(buf), "wl%d_vifs", u);
        if (!strcmp(k, buf)) return (char *)vifs_list[u];
        for (int b = 1; b <= 15; b++) {
            snprintf(buf, sizeof(buf), "wl%d.%d_bss_enabled", u, b);
            if (!strcmp(k, buf)) return (char *)vif_enabled[u];
            snprintf(buf, sizeof(buf), "wl%d.%d_mode", u, b);
            if (!strcmp(k, buf)) return (char *)vif_mode[u];
        }
    }
    return NULL;
}
#define nvram_safe_get(k) (nvram_get(k) ?: "")
#define nvram_match(k, v) (!strcmp(nvram_safe_get(k), v))
static char *find_in_list(const char *hay, const char *needle) {
    const char *p = hay;
    size_t nlen;
    if (!hay || !needle || !*hay || !*needle)
        return NULL;
    nlen = strlen(needle);
    while (*p) {
        size_t len;
        p += strspn(p, " \t\r\n");
        len = strcspn(p, " \t\r\n");
        if (len == nlen && !memcmp(p, needle, len))
            return (char *)p;
        p += len;
    }
    return NULL;
}
static int wl_ioctl(char *dev, int cmd, void *p, int len) {
    assert(cmd == WLC_GET_INSTANCE && len == sizeof(int));
    if (strncmp(dev, "wl", 2) || dev[2] < '0' || dev[2] > '2') return -1;
    *(int *)p = dev[2] - '0';
    return 0;
}
static int wl_bssiovar_get(char *dev, char *key, int idx, void *p, int len) {
    int u = dev[2] - '0';
    assert(!strcmp(key, "pspretend_retry_limit") && len == sizeof(int) && u >= 0 && u <= 2 && idx >= 0 && idx <= 15);
    get_cnt[u][idx]++;
    *(int *)p = cur_val[u][idx];
    return 0;
}
static int wl_bssiovar_setint(char *dev, char *key, int idx, int val) {
    int u = dev[2] - '0';
    assert(!strcmp(key, "pspretend_retry_limit") && val == 5 && u >= 0 && u <= 2 && idx >= 0 && idx <= 15);
    set_cnt[u][idx]++;
    cur_val[u][idx] = val;
    return 0;
}
static int f_write_string(const char *path, const char *val, unsigned flags, unsigned cmode) {
    (void)flags; (void)cmode;
    FILE *f = fopen(path, "w");
    if (!f) return -1;
    fputs(val, f);
    fclose(f);
    return 0;
}
''' + chunk_test + r'''
static void assert_rps(const char *dev, const char *expect) {
    char p[128], buf[16] = {0};
    snprintf(p, sizeof(p), "./sysnet/%s/queues/rx-0/rps_cpus", dev);
    FILE *f = fopen(p, "r");
    assert(f && fgets(buf, sizeof(buf), f));
    fclose(f);
    assert(!strcmp(buf, expect));
}
int main(void) {
    /* 1. [2026.18] RPS reset to 0 (CPU3 clean core) + strict whitelist rejection */
    bt10_apply_all_wifi_rps();
    assert_rps("wl0", "0"); assert_rps("wl0.1", "0"); assert_rps("wds0.1", "0"); assert_rps("wds0.0.1", "0");
    assert_rps("wl1", "0"); assert_rps("wl1.1", "0"); assert_rps("wds1.1", "0"); assert_rps("wds1.0.1", "0");
    assert_rps("wl2", "0"); assert_rps("wl2.1", "0"); assert_rps("wds2.1", "0"); assert_rps("wds2.0.1", "0");
    {
        char buf[16] = {0};
        FILE *f = fopen("./sysnet/wl0/queues/rx-1/rps_cpus", "r");
        assert(f && fgets(buf, sizeof(buf), f));
        fclose(f);
        assert(!strcmp(buf, "0"));
    }
    static const char *const bad_devs[] = {
        "eth0", "wl3", "wl0foo", "wds0bar",
        "wl0.", "wds0.", "wl0.abc", "wl00foo", "wl10", "wl00",
        "wds0", "wds00", "wds10", "wl0.1abc", "wl0..1", "wl0.1.2",
        "wds0.0.", "wds0..1", "wl0.1;touch _pwn",
        "wl0.111111111111111111111111111111111111111111111111111111111111"
    };
    for (size_t i = 0; i < sizeof(bad_devs) / sizeof(bad_devs[0]); i++) {
        assert_rps(bad_devs[i], "8");
        bt10_apply_wifi_rps(bad_devs[i]);
        assert_rps(bad_devs[i], "8");
    }
    assert(access("_pwn", F_OK) != 0);
    bt10_apply_wifi_rps(NULL);
    bt10_apply_wifi_rps("");
    bt10_apply_wifi_rps("..");
    bt10_apply_wifi_rps("../wl0");
    bt10_apply_wifi_rps("wl0/../eth0");
    bt10_apply_wifi_rps("wl0;id");
    bt10_apply_wifi_rps("wl0.12345678901234");
    /* 1b. find_in_list token boundary check */
    assert(find_in_list("wl0.10", "wl0.1") == NULL);
    assert(find_in_list("wl0.10 wl0.1", "wl0.1") != NULL);
    assert(find_in_list("wl0.1\twl0.10", "wl0.1") != NULL);
    /* 2. CAP tri-band primary + fronthaul AP VIFs upgraded 0 -> 5; backhaul wl0.2 skipped */
    bt10_vif_pspretend("wl0", 0, -1);
    bt10_vif_pspretend("wl1", 1, -1);
    bt10_vif_pspretend("wl2", 2, -1);
    assert(cur_val[0][0] == 5 && cur_val[0][1] == 5 && cur_val[0][2] == 0 && get_cnt[0][2] == 0);
    assert(cur_val[1][0] == 5 && cur_val[1][1] == 5);
    assert(cur_val[2][0] == 5 && cur_val[2][1] == 5);
    /* 2b. Primary b=0 explicit user "0" override preserved; apg_br0_bh_wlifnames="wl0.10" does NOT skip wl0.1 */
    memset(cur_val, 0, sizeof(cur_val));
    memset(set_cnt, 0, sizeof(set_cnt));
    memset(get_cnt, 0, sizeof(get_cnt));
    override_key = "wl0_pspretend_retry_limit"; override_val = "0";
    vifs_list[0] = "wl0.1 wl0.10";
    bh_list = "wl0.10";
    bt10_vif_pspretend("wl0", 0, -1);
    assert(set_cnt[0][0] == 0 && cur_val[0][0] == 0);
    assert(set_cnt[0][1] == 1 && cur_val[0][1] == 5);
    assert(get_cnt[0][10] == 0 && set_cnt[0][10] == 0 && cur_val[0][10] == 0);
    override_val = "5";
    bt10_vif_pspretend("wl0", 0, -1);
    assert(set_cnt[0][0] == 1 && cur_val[0][0] == 5);
    override_key = NULL; override_val = NULL;
    vifs_list[0] = "wl0.1 wl0.2";
    bh_list = "wl0.2";
    /* 3. RE mode: primary STA/WET/PSR/PSTA/empty-in-sta_phy STRICTLY skips b==0 (0 gets/sets),
     * while RE fronthaul AP VIFs (wl0.1, wl1.1, wl2.1) ARE still guarded 0 -> 5! */
    memset(cur_val, 0, sizeof(cur_val));
    memset(set_cnt, 0, sizeof(set_cnt));
    memset(get_cnt, 0, sizeof(get_cnt));
    re_mode = 1;
    primary_mode[0] = "wet"; primary_mode[1] = "sta"; primary_mode[2] = "";
    bt10_vif_pspretend("wl0", 0, -1);
    bt10_vif_pspretend("wl1", 1, -1);
    bt10_vif_pspretend("wl2", 2, -1);
    assert(get_cnt[0][0] == 0 && set_cnt[0][0] == 0 && cur_val[0][1] == 5);
    assert(get_cnt[1][0] == 0 && set_cnt[1][0] == 0 && cur_val[1][1] == 5);
    assert(get_cnt[2][0] == 0 && set_cnt[2][0] == 0 && cur_val[2][1] == 5);
    /* 4. Explicit non-5 user override respected; explicit "5" allowed; non-zero driver preserved */
    memset(cur_val, 0, sizeof(cur_val));
    memset(set_cnt, 0, sizeof(set_cnt));
    override_key = "wl1.1_pspretend_retry_limit"; override_val = "0";
    bt10_vif_pspretend("wl1.1", 1, 1);
    assert(set_cnt[1][1] == 0 && cur_val[1][1] == 0);
    override_val = "5";
    bt10_vif_pspretend("wl1.1", 1, 1);
    assert(set_cnt[1][1] == 1 && cur_val[1][1] == 5);
    override_key = NULL; override_val = NULL;
    cur_val[2][1] = 3; set_cnt[2][1] = 0;
    bt10_vif_pspretend("wl2.1", 2, 1);
    assert(set_cnt[2][1] == 0 && cur_val[2][1] == 3);
    puts("PASS lan.c RPS mapping/validation and tri-band pspretend_retry_limit guard");
    return 0;
}
'''
        for dev in ("wl0", "wl0.1", "wds0.1", "wds0.0.1", "wl1", "wl1.1", "wds1.1", "wds1.0.1",
                    "wl2", "wl2.1", "wds2.1", "wds2.0.1", "eth0", "wl3", "wl0foo", "wds0bar",
                    "wl0.", "wds0.", "wl0.abc", "wl00foo", "wl10", "wl00",
                    "wds0", "wds00", "wds10", "wl0.1abc", "wl0..1", "wl0.1.2",
                    "wds0.0.", "wds0..1", "wl0.1;touch _pwn", "wl0." + "1" * 60):
            rp = self.d / "sysnet" / dev / "queues/rx-0/rps_cpus"
            rp.parent.mkdir(parents=True, exist_ok=True)
            rp.write_text("8")
        rp1 = self.d / "sysnet" / "wl0" / "queues/rx-1/rps_cpus"
        rp1.parent.mkdir(parents=True, exist_ok=True)
        rp1.write_text("8")
        src = self.d / "lan_guard.c"
        src.write_text(code)
        cc = shlex.split(os.getenv("CC", "cc"))
        subprocess.run([*cc, "-std=gnu99", "-Wall", "-Wextra", "-Werror", "-O2",
                        str(src), "-o", "lan_guard"], cwd=self.d, check=True)
        subprocess.run(["./lan_guard"], cwd=self.d, check=True)

    @unittest.skipUnless(HAVE_ARM, "set QEMU_ARM and BT10_ROOTFS")
    def test_arm_irq(self):
        self.interrupts(True)

if __name__ == "__main__":
    unittest.main(verbosity=2)
