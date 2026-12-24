#!/bin/sh
# On a BT10, run while a client transfers data. Supply the actual logical WAN
# and optionally its verified physical Ethernet interface. No configuration writes.
set -eu
usage() {
    echo "Usage: sh $0 WAN_INTERFACE [PHYSICAL_ETHERNET_INTERFACE]" >&2
    exit 2
}
[ "$#" -ge 1 ] && [ "$#" -le 2 ] || usage
for dev in "$@"; do
    case "$dev" in
        ''|[.-]*|*[!a-zA-Z0-9_.-]*) usage ;;
    esac
    [ -d "/sys/class/net/$dev" ] || usage
done
wan=$1
if [ "$#" = 2 ]; then
    case "$2" in eth[0-9]*) ;; *) usage ;; esac
fi
for key in sw_mode re_mode qos_enable rb_enable rog_enable bt10_sqm bt10_sqm_up bt10_sqm_down \
           smart_haul_enable smarthaul_enable mld_enable bt10_mlo_latency; do
    printf '%s=%s\n' "$key" "$(nvram get "$key")"
done
for step in 1 2; do
    if [ "$step" = 2 ]; then sleep 3; fi
    printf '\nSample %s, uptime ' "$step"
    cat /proc/uptime
    for file in /var/run/bt10-sqm.status /var/run/bt10-mlo-latency.status; do
        if [ -r "$file" ]; then printf '%s ' "$file"; cat "$file"; fi
    done
    for iface in "$wan" bt10ifb0; do
        [ -d "/sys/class/net/$iface" ] || continue
        printf '%s TX=%s RX=%s bytes\n' "$iface" \
            "$(cat "/sys/class/net/$iface/statistics/tx_bytes")" \
            "$(cat "/sys/class/net/$iface/statistics/rx_bytes")"
        tc -s qdisc show dev "$iface"
    done
    tc -s filter show dev "$wan" parent ffff: || :
    grep '^cpu[0-9]' /proc/stat
    grep -E 'NET_RX|NET_TX' /proc/softirqs
    if [ "$#" = 2 ] && command -v archerctl >/dev/null 2>&1; then
        archerctl hw_txq port-get --if "$2" || echo "Hardware queue query unavailable"
    fi
    if command -v wl >/dev/null 2>&1; then
        for unit in 0 1 2; do
            radio=$(nvram get "wl${unit}_ifname")
            case "$radio" in ''|[.-]*|*[!a-zA-Z0-9_.-]*) continue ;; esac
            [ -d "/sys/class/net/$radio" ] || continue
            printf 'wl%s %s\n' "$unit" "$radio"
            wl -i "$radio" chanspec || :
            wl -i "$radio" bs_data -noreset -raw 2>&1 |
                sed -r 's/([[:xdigit:]]{2}:){5}[[:xdigit:]]{2}/station/g'
        done
    fi
done
