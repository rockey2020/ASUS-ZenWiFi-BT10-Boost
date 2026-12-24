#!/bin/sh
# BT10 RE uplink only. No startup hooks, NVRAM writes or changes to acceleration.
# Use only while generating steady traffic over a single backhaul.
set -f
umask 077
export LC_ALL=C
state=/var/run/bt10-backhaul-qos
net=/sys/class/net

usage() {
    echo "Usage: $0 monitor wlN [seconds]  (passive, default 5)"
    echo "       $0 trial wlN rate_kbit seconds --apply"
    echo "       $0 stop"
    echo "Trial: 1000..2500000 kbit/s, 15..120 seconds, probes private LAN gateway."
    echo "Requires active traffic, one forwarding wireless STA and no existing QoS."
}
fail() { echo "bt10-backhaul-qos: $*" >&2; exit 1; }
valid_if() { case "$1" in wl[012]) return 0 ;; *) return 1 ;; esac; }
number() {
    case "$1" in ''|0*|*[!0-9]*) return 1 ;; esac
    [ "${#1}" -le 7 ] && [ "$1" -ge "$2" ] && [ "$1" -le "$3" ]
}
now() { awk '{print int($1)}' /proc/uptime; }

# Only a single unambiguous associated STA forwarding on the LAN bridge.
role() {
    local names phy i mode bssid active=""
    [ "$(nvram get productid)" = BT10 ] && [ "$(nvram get re_mode)" = 1 ] || return 1
    names=$(nvram get sta_ifnames) || return 1
    phy=$(nvram get sta_phy_ifnames) || return 1
    case " $phy " in *" dpsta "*) return 1 ;; *" $dev "*) ;; *) return 1 ;; esac
    [ "$(cat "$net/br0/brif/$dev/state")" = 3 ] || return 1
    for i in $names; do
        valid_if "$i" || return 1
        mode=$(wl -i "$i" ap) || return 1
        case "$mode" in 1) continue ;; 0) ;; *) return 1 ;; esac
        bssid=$(wl -i "$i" bssid) || return 1
        case "$bssid" in 00:00:00:00:00:00) continue ;; esac
        echo "$bssid" | awk -F: '
          NF != 6 || $1 !~ /[02468aAcCeE]$/ {exit 1}
          {for(i=1;i<=6;i++) if ($i !~ /^[0-9a-fA-F][0-9a-fA-F]$/) exit 1}
        ' || return 1
        [ -z "$active" ] && [ "$i" = "$dev" ] || return 1
        active=$bssid
    done
    [ -n "$active" ] && echo "$active"
}

# Refuse explicit handles, multi-queue hierarchies, clsact and ingress.
plain() {
    local q
    q=$(tc qdisc show dev "$1") || return 1
    echo "$q" | awk '
      NR == 1 && $1 == "qdisc" && ($2 == "fq" || $2 == "noqueue") &&
          $3 == "0:" && $4 == "root" {kind=$2}
      END { if (NR != 1 || !kind) exit 1; print kind }'
}
no_qos() {
    local i key value
    [ "$(nvram get qos_enable)" = 0 ] && plain br0 >/dev/null || return 1
    for key in rog_enable rb_enable; do
        value=$(nvram get "$key") || return 1
        case "$value" in ''|0) ;; *) return 1 ;; esac
    done
    for i in wl0 wl1 wl2; do
        for key in "$i" $(nvram get "${i}_vifnames"); do
            value=$(nvram get "${key}_bw_enabled") || return 1
            case "$value" in ''|0) ;; *) return 1 ;; esac
        done
    done
}
gateway() {
    local routes
    routes=$(ip -4 route show default) || return 1
    echo "$routes" | awk '
      END {
        if (NR != 1 || $1 != "default" || $2 != "via" || $4 != "dev" || $5 != "br0")
          exit 1
        if (split($3,a,"[.]") != 4) exit 1
        for (i=1;i<=4;i++) if (a[i] !~ /^[0-9]+$/ || a[i]>255) exit 1
        if (a[1]==10 || (a[1]==172 && a[2]>=16 && a[2]<=31) ||
            (a[1]==192 && a[2]==168)) print $3
        else exit 1
      }'
}
probe() {
    local out
    out=$(ping -I br0 -q -c 3 -W 1 -w 4 "$peer") || return 1
    echo "$out" | awk '
      /^3 packets transmitted, 3 packets received, 0% packet loss$/ {ok=1}
      /^round-trip min\/avg\/max = / {
        if (split($4,r,"/")==3 && r[2] ~ /^[0-9]+[.][0-9]+$/) avg=r[2]
      }
      END {if (!ok || avg=="") exit 1; print avg}'
}

# Count the leaf only. Root and leaf count the same traffic. Do arithmetic
# in awk because ARM sh arithmetic may wrap large byte counters.
snapshot() {
    local bytes stats
    bytes=$(cat "$net/$dev/statistics/tx_bytes") || return 1
    stats=$(tc -s qdisc show dev "$dev") || return 1
    echo "$stats" | awk -v tx="$bytes" -v kind="$1" -v t="$(now)" '
      /^qdisc / {pick=($2 == kind && ((kind=="fq_codel" && $3=="b711:" && $4=="parent" && $5=="b710:1") ||
                (kind!="fq_codel" && $3=="0:" && $4=="root"))); next}
      pick && $1=="Sent" && $2~/^[0-9]+$/ && $3=="bytes" {sent=$2; n++; pick=0}
      END {if(tx !~ /^[0-9]+$/ || t !~ /^[0-9]+$/ || n!=1) exit 1
           print t,tx,sent}'
}
measure() {
    awk -v first="$1" -v last="$2" -v kind="$3" -v floor="$4" 'BEGIN {
      split(first,a); split(last,b)
      dt=b[1]-a[1]; tx=b[2]-a[2]; q=b[3]-a[3]
      if(dt<=0 || tx<0 || q<0) exit 1
      kbps=tx*8/(1000*dt)
      printf "tx_bytes=%.0f qdisc_bytes=%.0f rate_kbit=%.0f\n",tx,q,kbps > "/dev/stderr"
      if(tx<65536 || kbps<floor) exit 1
      if(kind!="noqueue" && (q<tx*0.8 || q>tx*1.25)) exit 1
      printf "%.0f\n",kbps
    }'
}

# The state contains only an owner token, interface, ifindex and original
# default kind. Serialize stop, foreground cleanup and the independent timer.
release() (
    flock -x 9 || return 1
    [ -s "$state" ] || return 0
    read -r id dev idx original < "$state" || return 1
    [ "$1" = stop ] || [ "$1" = "$id" ] || return 0
    valid_if "$dev" || return 1
    if [ "$(cat "$net/$dev/ifindex")" = "$idx" ]; then
        q=$(tc qdisc show dev "$dev") || return 1
        if echo "$q" | awk '$1=="qdisc" && $2=="htb" && $3=="b710:" && $4=="root" {yes=1} END {exit !yes}'; then
            tc qdisc del dev "$dev" root handle b710: || return 1
            echo "Removed trial from $dev"
        fi
        if [ "$(plain "$dev")" != "$original" ]; then
            echo "Interface configuration changed. Leaving foreign qdiscs untouched." >&2
            rm -f "$state"
            return 1
        fi
    fi
    rm -f "$state"
) 9>"$state.lock"

still_ours() {
    local id rest
    [ -s "$state" ] && read -r id rest < "$state" && [ "$id" = "$token" ]
}
guard() {
    [ "$(cat "$net/$dev/ifindex")" = "$idx" ] &&
    [ "$(role)" = "$association" ] && no_qos && [ "$(gateway)" = "$peer" ]
}
install_trial() (
    flock -x 9 || return 1
    [ ! -e "$state" ] && guard && [ "$(plain "$dev")" = "$original" ] || return 1
    kill -0 "$watch" 2>/dev/null && [ "$(now)" -lt "$deadline" ] || return 1
    echo "$token $dev $idx $original" > "$state" || return 1
    # add is exclusive. Never replace another owner's qdisc.
    if ! tc qdisc add dev "$dev" root handle b710: htb default 1; then
        rm -f "$state"
        return 1
    fi
    tc class add dev "$dev" parent b710: classid b710:1 htb rate "${rate}kbit" ceil "${rate}kbit" quantum 1514 &&
    tc qdisc add dev "$dev" parent b710:1 handle b711: fq_codel
) 9>"$state.lock"

case "$1" in
    stop) [ "$#" = 1 ] || fail "unexpected arguments"; release stop; exit $? ;;
    monitor)
        [ "$#" = 2 ] || [ "$#" = 3 ] || fail "monitor wlN [seconds]"
        seconds=${3-5}
        number "$seconds" 1 120 || fail "invalid duration" ;;
    trial)
        [ "$#" = 5 ] && [ "$5" = --apply ] || fail "trial requires explicit --apply"
        rate=$3; seconds=$4
        number "$rate" 1000 2500000 && number "$seconds" 15 120 || fail "invalid rate or duration" ;;
    ''|help|--help) usage; exit 0 ;;
    *) usage >&2; exit 2 ;;
esac
dev=$2
valid_if "$dev" || fail "only wl0, wl1 or wl2"
idx=$(cat "$net/$dev/ifindex") || fail "interface unavailable"
association=$(role) || fail "not a single forwarding BT10 RE wireless STA"
original=$(plain "$dev") || fail "non-default or unsupported qdisc"
echo "$dev: forwarding STA, qdisc=$original"
if [ "$1" = monitor ]; then
    no_qos || echo "QoS conflict or unknown status. Trial unavailable."
    first=$(snapshot "$original") || fail "no counters"
    sleep "$seconds" || exit 1
    [ "$(role)" = "$association" ] && [ "$(cat "$net/$dev/ifindex")" = "$idx" ] || fail "role changed"
    last=$(snapshot "$original") || fail "no counters"
    measure "$first" "$last" "$original" 0 >/dev/null || fail "insufficient traffic or qdisc mismatch"
    [ "$original" != noqueue ] || echo "noqueue: coverage can only be tested during a trial"
    exit 0
fi

no_qos || fail "existing QoS or unknown status"
peer=$(gateway) || fail "no single private IPv4 gateway on br0"
first=$(snapshot "$original") || fail "no counters"
baseline=$(probe) || fail "baseline packet loss or missing RTT"
last=$(snapshot "$original") || fail "no counters"
base_rate=$(measure "$first" "$last" "$original" 0) || fail "insufficient traffic or bypass"
minimum=$(awk -v a="$base_rate" -v b="$rate" 'BEGIN {print int((a<b?a:b)/2)}')
echo "baseline_ms=$baseline rate_kbit=$base_rate"
token=$$
deadline=$(( $(now) + seconds ))
trap 'rc=$?; trap - EXIT; release "$token" || rc=1; exit "$rc"' EXIT
trap 'exit 1' INT TERM HUP
# Start before any modification. A detached timer also handles SIGKILL.
(
    trap - EXIT
    trap '' INT TERM HUP
    while [ "$(now)" -lt "$deadline" ] && kill -0 "$token" 2>/dev/null; do
        sleep 1 || break
    done
    release "$token" || logger -t bt10-backhaul-qos "Check trial cleanup on $dev"
) </dev/null >/dev/null 2>&1 &
watch=$!
kill -0 "$watch" 2>/dev/null || fail "watchdog unavailable"
install_trial || fail "cannot install exclusive trial"
echo "Trial active for up to $seconds seconds. Stop with: bt10-backhaul-qos stop"
while still_ours; do
    left=$((deadline - $(now)))
    [ "$left" -gt 0 ] || break
    if [ "$left" -le 4 ]; then sleep 1; continue; fi
    kill -0 "$watch" 2>/dev/null || fail "watchdog stopped"
    first=$(snapshot fq_codel) || fail "missing trial counters"
    avg=$(probe) || fail "gateway packet loss"
    last=$(snapshot fq_codel) || fail "missing trial counters"
    guard || fail "role, gateway or QoS changed"
    echo "avg_ms=$avg"
    awk -v a="$avg" -v b="$baseline" 'BEGIN {exit (a>b*2+5 || a>b+20)}' || fail "RTT regression"
    measure "$first" "$last" fq_codel "$minimum" >/dev/null || fail "throughput drop or qdisc bypass"
done
