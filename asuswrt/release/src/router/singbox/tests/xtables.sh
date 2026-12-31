#!/usr/bin/env bash
# Validate BT10 sing-box ARM user-space iptables/ip6tables v1.4.12.2 syntax
# against the real rootfs xtables-multi binary and plugins under qemu-arm.
set -eu
if [[ $# != 3 ]]; then
    echo "Usage: $0 IPTABLES_DIRECTORY QEMU_ARM ARM_SYSROOT" >&2
    exit 2
fi
base=$(realpath "$1")
qemu=$(realpath "$2")
sysroot=$(realpath "$3")
if [[ -x $base/usr/sbin/xtables-multi ]]; then
    multi=$base/usr/sbin/xtables-multi
    libs=$base/usr/lib
    extensions=$libs/xtables
else
    multi=$base/iptables/.libs/xtables-multi
    libs=$base/libxtables/.libs:$base/libiptc/.libs
    extensions=$base/extensions
fi

parse_rule() {
    "$qemu" -L "$sysroot" -E "LD_LIBRARY_PATH=$libs" -E "XTABLES_LIBDIR=$extensions" \
        "$multi" "$@" -h >/dev/null
}

for program in iptables ip6tables; do
    suf=4
    if [[ $program == ip6tables ]]; then suf=6; fi

    # BT10_SB_TP: local/broadcast/multicast/reserved/control-port exemptions -> MAC bypass -> pure TPROXY (zero CONNMARK)
    if [[ $program == ip6tables ]]; then
        parse_rule "$program" -t mangle -A BT10_SB_TP ! -d 2000::/3 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_TP -s fe80::/10 -j RETURN
    else
        parse_rule "$program" -t mangle -A BT10_SB_TP -m addrtype --dst-type LOCAL -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_TP -m addrtype --dst-type BROADCAST,MULTICAST -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_TP -d 192.168.0.0/16 -j RETURN
    fi
    parse_rule "$program" -t mangle -A BT10_SB_TP -p tcp -m multiport --dports 53,853 -j RETURN
    parse_rule "$program" -t mangle -A BT10_SB_TP -p udp -m multiport --dports 53,67,68,500,546,547,853,4500 -j RETURN
    parse_rule "$program" -t mangle -A BT10_SB_TP -m mac --mac-source 02:00:00:00:00:01 -j RETURN
    parse_rule "$program" -t mangle -A BT10_SB_TP -p tcp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000
    parse_rule "$program" -t mangle -A BT10_SB_TP -p udp -j TPROXY --on-port 17890 --tproxy-mark 0x00040000/0x00040000
    parse_rule "$program" -t mangle -A PREROUTING -i br0 -j BT10_SB_TP

    # BT10_SB_QOS: WAN egress priority (native-UDP first-hop mark 0x10000, <=600B, 400/sec burst 64 -> CLASSIFY 0:7)
    parse_rule "$program" -t mangle -A BT10_SB_QOS -o lo -j RETURN
    parse_rule "$program" -t mangle -A BT10_SB_QOS -o br0 -j RETURN
    parse_rule "$program" -t mangle -A BT10_SB_QOS -m mark --mark 0x00010000/0x00010000 \
        -m length --length 0:600 -m hashlimit --hashlimit 400/sec --hashlimit-burst 64 \
        --hashlimit-mode srcip --hashlimit-name "sb_rt${suf}" -j CLASSIFY --set-class 0:7
    parse_rule "$program" -t mangle -A POSTROUTING -j BT10_SB_QOS

    # BT10_SB_OUT: LAN/Wi-Fi downlink priority in POSTROUTING -o br0 (zero OUTPUT ip_route_me_harder)
    parse_rule "$program" -t mangle -A BT10_SB_OUT ! -p udp -j RETURN
    if [[ $program == ip6tables ]]; then
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s ::1/128 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s fe80::/10 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s fc00::/7 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s ff00::/8 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s 2001:db8:cafe::/48 -j RETURN
    else
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s 192.168.50.0/24 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s 127.0.0.0/8 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s 169.254.0.0/16 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s 10.0.0.0/8 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s 172.16.0.0/12 -j RETURN
        parse_rule "$program" -t mangle -A BT10_SB_OUT -s 192.168.0.0/16 -j RETURN
    fi
    parse_rule "$program" -t mangle -A BT10_SB_OUT -p udp -m multiport --sports 53,443,5353,1900 -j RETURN
    parse_rule "$program" -t mangle -A BT10_SB_OUT -p udp -m length --length 0:512 \
        -m hashlimit --hashlimit 250/sec --hashlimit-burst 64 \
        --hashlimit-mode dstip --hashlimit-name "sb_lan_rt${suf}" -j DSCP --set-dscp-class CS4
    parse_rule "$program" -t mangle -A POSTROUTING -o br0 -j BT10_SB_OUT

    # BT10_SB_IN: filter INPUT guards
    parse_rule "$program" -A BT10_SB_IN -i br0 -m mark --mark 0x00040000/0x00040000 -j ACCEPT
    parse_rule "$program" -A BT10_SB_IN -p tcp --dport 17890 -j DROP
    parse_rule "$program" -A BT10_SB_IN -p udp --dport 17890 -j DROP
    parse_rule "$program" -I INPUT -j BT10_SB_IN

    echo "PASS $program BT10_SB_TP (zero-CONNMARK TPROXY+BROADCAST,MULTICAST), BT10_SB_QOS (CLASSIFY 0:7), BT10_SB_OUT (POSTROUTING DSCP CS4), BT10_SB_IN syntax"
done
