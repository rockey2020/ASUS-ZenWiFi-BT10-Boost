#!/usr/bin/env bash
# Validate the BT10 ARM user-space parser without depending on host NAT support.
# Use either the built iptables-1.4.x tree or its installed package root.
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
    loopback=127.0.0.1
    if [[ $program == ip6tables ]]; then loopback=::1; fi
    for proto in udp tcp; do
        dns=(-p "$proto" --dport 53)
        owner=(-m owner '!' --gid-owner 45353)
        sbmark=(-m mark '!' --mark 0x00020000/0x00020000)
        redirect=(-j REDIRECT --to-ports 53)
        parse_rule "$program" -t nat -I PREROUTING -i br0 "${dns[@]}" "${redirect[@]}"
        parse_rule "$program" -t nat -I OUTPUT "${dns[@]}" "${owner[@]}" "${sbmark[@]}" "${redirect[@]}"
        parse_rule "$program" -I OUTPUT '!' -d "$loopback" "${dns[@]}" "${owner[@]}" "${sbmark[@]}" -j DROP
        parse_rule "$program" -I OUTPUT '!' -o lo -p "$proto" --dport 853 "${owner[@]}" -j DROP
        parse_rule "$program" -I INPUT "${dns[@]}" -m policy --dir in --pol ipsec -j ACCEPT
        echo "PASS $program $proto REDIRECT, owner, mark and IPsec policy syntax"
    done
done
for port in 65536 60-53 53junk; do
    if parse_rule ip6tables -t nat -I PREROUTING -p udp -j REDIRECT --to-ports "$port" 2>/dev/null; then
        echo "Unexpected acceptance of invalid --to-ports $port" >&2
        exit 1
    fi
done
