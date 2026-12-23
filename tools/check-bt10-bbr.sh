#!/bin/sh
# Read-only. Pass a plain kernel .config on a build host, or run without
# arguments on the router to check both the build and the active defaults.
set -eu

check_config() {
    awk -F= '
        BEGIN {
            want["CONFIG_TCP_CONG_BBR"] = "y"
            want["CONFIG_DEFAULT_BBR"] = "y"
            want["CONFIG_DEFAULT_TCP_CONG"] = "\"bbr\""
            want["CONFIG_NET_SCH_FQ"] = "y"
            want["CONFIG_NET_SCH_HTB"] = "y"
            want["CONFIG_NET_SCH_FQ_CODEL"] = "y"
            want["CONFIG_NET_SCH_CAKE"] = "y"
            want["CONFIG_NET_SCH_INGRESS"] = "y"
            want["CONFIG_NET_CLS_MATCHALL"] = "y"
            want["CONFIG_NET_ACT_MIRRED"] = "y"
            want["CONFIG_IFB"] = "y"
            want["CONFIG_NET_SCH_DEFAULT"] = "y"
            want["CONFIG_DEFAULT_FQ"] = "y"
            want["CONFIG_DEFAULT_NET_SCH"] = "\"fq\""
        }
        $1 in want { seen[$1]++; value[$1] = $2 }
        END {
            for (key in want) {
                if (seen[key] != 1 || value[key] != want[key]) {
                    print "Expected exactly one " key "=" want[key]
                    failed = 1
                }
            }
            exit failed
        }'
    echo "Kernel config OK: BBR and FQ defaults, HTB, FQ-CoDel, CAKE and IFB support"
}

case $# in
    1) check_config < "$1"; exit 0 ;;
    0) ;;
    *) echo "Usage: $0 [kernel.config]" >&2; exit 2 ;;
esac

uname -r
zcat /proc/config.gz | check_config
cc=$(cat /proc/sys/net/ipv4/tcp_congestion_control)
qdisc=$(cat /proc/sys/net/core/default_qdisc)
available=$(cat /proc/sys/net/ipv4/tcp_available_congestion_control)
printf 'TCP algorithms: %s\nTCP default: %s\nDefault qdisc: %s\n' "$available" "$cc" "$qdisc"
# QoS, multi-queue hardware and virtual devices may use their own qdiscs.
if command -v tc >/dev/null 2>&1; then
    tc qdisc show || echo "Could not list interface qdiscs" >&2
fi
case " $available " in
    *" bbr "*) ;;
    *) echo "BBR is unavailable" >&2; exit 1 ;;
esac
if [ "$cc" != bbr ] || [ "$qdisc" != fq ]; then
    echo "Active defaults differ from the kernel configuration" >&2
    exit 1
fi
echo "Active defaults OK"
