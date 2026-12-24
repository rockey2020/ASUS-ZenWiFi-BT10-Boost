#!/bin/sh
# BT10 RE uplink only. No NVRAM writes or changes to global QoS/acceleration.
set -f
umask 077
export LC_ALL=C
state=/var/run/bt10-backhaul-qos
net=/sys/class/net
action=$1

usage() {
    echo "Usage: $0 monitor wlN [seconds]  (passive, default 5)"
    echo "       $0 trial wlN rate_kbit seconds --apply"
    echo "       $0 auto [--resume]  (foreground, normally started by rc)"
    echo "       $0 status | stop | shutdown"
    echo "Stop pauses auto until reboot or --resume. rc uses shutdown without pausing."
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
    local names phy i mode bssid status active=""
    [ "$(nvram get productid)" = BT10 ] && [ "$(nvram get re_mode)" = 1 ] || return 1
    if [ "$action" = auto ]; then
        [ "$(nvram get amas_ifname)" = "$dev" ] || return 1
    fi
    names=$(nvram get sta_ifnames) || return 1
    phy=$(nvram get sta_phy_ifnames) || return 1
    case " $phy " in *" dpsta "*) return 1 ;; *" $dev "*) ;; *) return 1 ;; esac
    [ "$(cat "$net/br0/brif/$dev/state")" = 3 ] || return 1
    for i in $names; do
        valid_if "$i" || return 1
        mode=$(wl -i "$i" ap) || return 1
        case "$mode" in 1) continue ;; 0) ;; *) return 1 ;; esac
        # wl returns an error for the unassociated standby STAs that are
        # also present in sta_ifnames. Require positive confirmation.
        if ! bssid=$(wl -i "$i" bssid 2>/dev/null); then
            [ "$i" != "$dev" ] || return 1
            status=$(wl -i "$i" status) || return 1
            case "$status" in
                "Not associated."|"Not associated. Last associated with "*) continue ;;
                *) return 1 ;;
            esac
        fi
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
# RE firmware skips Adaptive QoS at the factory 1/1/0 settings. Check
# processes, generated configs, limits and the live hierarchy as well.
auto_qos_clear() {
    local q own=0
    [ "$(nvram get TM_EULA)" = 0 ] || return 1
    case "$(nvram get qos_enable)" in
        0) ;;
        1) [ "$(nvram get qos_type)" = 1 ] || return 1 ;;
        *) return 1 ;;
    esac
    pidof qosd qosmgmtd >/dev/null
    [ "$?" = 1 ] && [ ! -e /tmp/qos ] && [ ! -e /tmp/bwdpi/qosd.conf ] &&
        [ ! -e /jffs/TM/qosd.conf ] && [ ! -e /tmp/bwdpi/qos_rul ] || return 1
    still_ours && own=1
    q=$(tc qdisc show) || return 1
    echo "$q" | awk -v dev="$dev" -v own="$own" '
        $1!="qdisc" || $4!="dev" {bad=1; next}
        $5==dev {seen++}
        $5=="br0" {bridge++}
        $3=="0:" && ($2=="fq" || $2=="noqueue" || $2=="mq" || $2=="pfifo_fast") {next}
        own && $5==dev && $2=="htb" && $3=="b710:" && $6=="root" {root++; next}
        own && $5==dev && $2=="fq_codel" && $3=="b711:" && $6=="parent" && $7=="b710:1" {leaf++; next}
        {bad=1}
        END {exit (bad || bridge!=1 || seen!=1+own || root+0!=own || leaf+0!=own)}'
}
no_qos() {
    local i key value vifs extra=""
    if [ "$action" = auto ]; then
        auto_qos_clear || return 1
        extra="qos_obw qos_ibw qos_obw1 qos_ibw1"
    else
        [ "$(nvram get qos_enable)" = 0 ] || return 1
    fi
    plain br0 >/dev/null || return 1
    for key in rog_enable rb_enable re_rb_enable $extra; do
        value=$(nvram get "$key") || return 1
        case "$value" in ''|0) ;; *) return 1 ;; esac
    done
    for i in wl0 wl1 wl2; do
        vifs=$(nvram get "${i}_vifnames") || return 1
        for key in "$i" $vifs; do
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
    out=$(ping -I br0 -q -c 3 -W 1 -w 4 "$peer" 8>&-) || return 1
    echo "$out" | awk -v field="${1:-2}" '
      /^3 packets transmitted, 3 packets received, 0% packet loss$/ {ok=1}
      /^round-trip min\/avg\/max = / {
        if (split($4,r,"/")!=3) exit 1
        for(i=1;i<=3;i++) if (r[i] !~ /^[0-9]+[.][0-9]+$/) exit 1
        if (r[1]+0<=r[2]+0 && r[2]+0<=r[3]+0) avg=r[field]
      }
      END {if (!ok || avg=="") exit 1; print avg}'
}

# Count the leaf only. Root and leaf count the same traffic. Do arithmetic
# in awk because ARM sh arithmetic may wrap large byte counters.
snapshot() {
    local bytes stats rx=0 t
    if [ "$action" = auto ]; then
        rx=$(cat "$net/$dev/statistics/rx_bytes") || return 1
        t=$(awk '{print $1}' /proc/uptime) || return 1
    else
        t=$(now) || return 1
    fi
    bytes=$(cat "$net/$dev/statistics/tx_bytes") || return 1
    stats=$(tc -s qdisc show dev "$dev") || return 1
    echo "$stats" | awk -v tx="$bytes" -v kind="$1" -v rx="$rx" -v t="$t" '
      /^qdisc / {pick=($2 == kind && ((kind=="fq_codel" && $3=="b711:" && $4=="parent" && $5=="b710:1") ||
                (kind!="fq_codel" && $3=="0:" && $4=="root"))); next}
      pick && $1=="Sent" && $2~/^[0-9]+$/ && $3=="bytes" {sent=$2; n++; pick=0}
      END {if(tx !~ /^[0-9]+$/ || rx !~ /^[0-9]+$/ || t !~ /^[0-9]+([.][0-9]+)?$/ || n!=1) exit 1
           print t,tx,sent,rx}'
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

# A new clsact or ingress conflicts with a trial but is independent of the
# egress root. Never let it block withdrawal of our own HTB subtree.
egress() {
    local q
    q=$(tc qdisc show dev "$dev") || return 1
    echo "$q" | awk '
      $1=="qdisc" && ($2=="ingress" || $2=="clsact") && $3=="ffff:" {next}
      $1=="qdisc" && $4=="root" {
         roots++
         if($2=="htb" && $3=="b710:") ours=1
         if($3=="0:" && ($2=="fq" || $2=="noqueue")) kind=$2
         next
      }
      $1=="qdisc" && $4=="parent" && $5=="b710:1" &&
           (($2=="fq_codel" && $3=="b711:") || $3=="0:") {leaf++; next}
      {foreign=1}
      END {
         if (roots!=1 || (ours && (leaf>1 || foreign))) exit 1
         if (ours) print "ours"
         else if (kind && !leaf && !foreign) print kind
         else print "foreign"
      }'
}

# The state contains only an owner token, interface, ifindex and original
# default kind. Serialize stop, foreground cleanup and the independent timer.
release() (
    flock -n 9 || { sleep 1; flock -n 9; } || return 1
    [ -s "$state" ] || return 0
    read -r id dev idx original < "$state" || return 1
    [ "$1" = stop ] || [ "$1" = "$id" ] || return 0
    valid_if "$dev" && number "$idx" 1 9999999 || return 1
    current_idx=$(cat "$net/$dev/ifindex") || return 1
    number "$current_idx" 1 9999999 || return 1
    if [ "$current_idx" = "$idx" ]; then
        kind=$(egress) || return 1
        if [ "$kind" = ours ]; then
            tc qdisc del dev "$dev" root handle b710: || return 1
            kind=$(egress) && [ "$kind" != ours ] || return 1
            echo "Removed trial from $dev"
        fi
        if [ "$kind" != "$original" ]; then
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
    running &&
    [ "$(cat "$net/$dev/ifindex")" = "$idx" ] &&
    [ "$(role)" = "$association" ] && no_qos && [ "$(gateway)" = "$peer" ]
}
install_trial() (
    flock -x 9 || return 1
    [ ! -e "$state" ] && guard && [ "$(plain "$dev")" = "$original" ] || return 1
    kill -0 "$watch" 2>/dev/null && [ "$(now)" -lt "$deadline" ] && running || return 1
    echo "$token $dev $idx $original" > "$state" || return 1
    # add is exclusive. Never replace another owner's qdisc.
    if ! tc qdisc add dev "$dev" root handle b710: htb default 1; then
        rm -f "$state"
        return 1
    fi
    tc class add dev "$dev" parent b710: classid b710:1 htb rate "${rate}kbit" ceil "${rate}kbit" quantum 1514 &&
    tc qdisc add dev "$dev" parent b710:1 handle b711: fq_codel
) 9>"$state.lock"

# No signalling by PID. A stop unpublishes ownership, which also cancels
# preflight. The persistent lock files themselves are never unlinked.
running() {
    local owner
    [ -s "$pidfile" ] && read -r owner < "$pidfile" && [ "$owner" = "$$" ] || return 1
    [ "$action" != auto ] || {
        [ ! -e "$state.paused" ] && [ "$(nvram get bt10_bh_qos)" = 1 ] &&
        [ "$(nvram get re_mode)" = 1 ] && [ "$(nvram get productid)" = BT10 ]
    }
}
claim() {
    exec 8>"$state.lease" || fail "cannot open lease"
    if ! flock -n 8; then
        [ "$action" = auto ] && [ "$1" != --resume ] && exit 0
        fail "already running"
    fi
    token=$$
    pidfile="$state.$action.pid"
    if [ -s "$state" ]; then release stop || fail "previous cleanup failed"; fi
    rm -f "$state.auto.pid" "$state.trial.pid" || fail "cannot reset lease"
    trap 'rc=$?; trap - EXIT; release "$token" || rc=1; rm -f "$pidfile"; exit "$rc"' EXIT
    trap 'exit 1' INT TERM HUP
    echo "$$" > "$pidfile" || fail "cannot publish lease"
}
stop_controller() {
    [ "$action" != stop ] || : > "$state.paused" || return 1
    rm -f "$state.auto.pid" "$state.trial.pid" || return 1
    release stop || return 1
    # Bound rc shutdown even if a driver command has stalled. Revoke any
    # owner that acquired the lease just before its PID was published.
    exec 8>"$state.lease" || return 1
    local i=0 tick=1
    while ! flock -n 8; do
        [ "$i" -lt 5 ] || return 1
        sleep "$tick" || return 1
        rm -f "$state.auto.pid" "$state.trial.pid" || return 1
        i=$((i+1))
    done
    [ ! -s "$state" ]
}
start_trial() {
    local started
    started=$(now) || return 1
    token=$$.$started
    deadline=$((started + seconds))
    # Start before any modification. The timer must not keep the lease
    # alive after a killed owner or block a wireless service restart.
    (
        trap - EXIT
        trap '' INT TERM HUP
        while [ "$(now)" -lt "$deadline" ] && kill -0 "$$" 2>/dev/null && [ -s "$pidfile" ]; do
            sleep 1 || break
            [ "$(now)" -le "$((started+4))" ] || still_ours || break
        done
        release "$token" || logger -t bt10-backhaul-qos "Check trial cleanup on $dev"
    ) 8>&- </dev/null >/dev/null 2>&1 &
    watch=$!
    kill -0 "$watch" 2>/dev/null && install_trial
}

# The passive window is long enough to reject short bursts. During probes
# track both directions so downlink saturation cannot set an uplink cap.
# noqueue has no usable pre-trial counts. Always check the new leaf.
window() {
    awk -v first="$1" -v last="$2" -v kind="$3" -v phase="$4" 'BEGIN {
        split(first,a); split(last,b)
        dt=b[1]-a[1]; tx=b[2]-a[2]; q=b[3]-a[3]; rx=b[4]-a[4]
        if (tx<0 || q<0 || rx<0 || (phase=="passive" ? dt<12 || dt>25 : dt<1.5 || dt>6)) exit 1
        if ((tx+rx)*8<=1000000*dt) {print "idle"; exit}
        kbps=tx*8/(1000*dt)
        if (kbps<50000 && phase!="shaped") exit 1
        if (rx*3>tx || (kind!="noqueue" && (q<tx*0.8 || q>tx*1.25))) exit 1
        printf "%.0f\n",kbps
    }'
}
pause_auto() {
    local left=$1
    while [ "$left" -gt 0 ]; do
        [ -s "$pidfile" ] && sleep 2 8>&- || return 1
        left=$((left-2))
    done
}
identify() {
    dev=$(nvram get amas_ifname) || return 1
    valid_if "$dev" && [ -r "$net/br0/brif/$dev/state" ] || return 1
    idx=$(cat "$net/$dev/ifindex") || return 1
    number "$idx" 1 9999999 || return 1
    peer=$(gateway) || return 1
    association=$(role) || return 1
    original=$(plain "$dev") || return 1
    identity="$dev $idx $association $peer $original"
}
sample() {
    local before after
    before=$(snapshot "$1") || return 1
    latency=$(probe "$2") || return 1
    after=$(snapshot "$1") || return 1
    speed=$(window "$before" "$after" "$1" "$3") || return 1
    guard
}
shape_auto() {
    local rates=$1 loaded="" n
    # Require every reply in both loaded probes to show inflation.
    for n in 1 2; do
        sample "$original" 1 loaded && [ "$speed" != idle ] || return 1
        awk -v a="$latency" -v b="$idle" 'BEGIN {exit (a<b+10 || a<2*b)}' || return 1
        rates="$rates $speed"
        loaded=$(awk -v a="$latency" -v b="$loaded" 'BEGIN {print (b=="" || a+0<b+0 ? a : b)}')
    done
    rate=$(awk -v rates="$rates" 'BEGIN {
        split(rates,a); lo=hi=a[1]+0
        for(i=2;i<=3;i++) {if(a[i]+0<lo) lo=a[i]+0; if(a[i]+0>hi) hi=a[i]+0}
        if (lo<0.85*hi) exit 1
        print int(lo*0.92)
    }') || return 1
    number "$rate" 1000 2500000 || return 1
    seconds=90
    start_trial || return 1
    echo "auto trial dev=$dev idle_ms=$idle loaded_ms=$loaded rate_kbit=$rate"
    while still_ours && [ "$((deadline-$(now)))" -gt 5 ]; do
        kill -0 "$watch" 2>/dev/null && running || return 1
        sample fq_codel 2 shaped && [ "$speed" != idle ] || return 1
        # Give up immediately on bypass, low throughput or no clear benefit.
        awk -v a="$latency" -v b="$loaded" -v s="$speed" -v r="$rate" 'BEGIN {
            exit (a>b*0.80 || a>b-5 || s<r*0.85 || s>r*1.10)
        }' || return 1
        echo "auto benefit avg_ms=$latency measured_kbit=$speed"
        pause_auto 8 || return 1
    done
}
automatic() {
    local prev="" link="" idle="" refresh=0 cooldown=0 current t load
    while running; do
        if ! identify; then
            link=""; prev=""
        else
            if [ "$identity" != "$link" ]; then
                link=$identity; prev=""; idle=""; refresh=0
            fi
            t=$(now) || return 1
            current=$(snapshot "$original") || current=""
            if [ -n "$prev" ] && [ -n "$current" ] &&
               load=$(window "$prev" "$current" "$original" passive) &&
               [ "$t" -ge "$cooldown" ] && running && no_qos; then
                if [ "$load" = idle ]; then
                    if [ "$t" -ge "$refresh" ]; then
                        refresh=$((t+300)); idle=""
                        if sample "$original" 2 idle && [ "$speed" = idle ]; then
                            idle=$latency
                        fi
                        current=""
                    fi
                elif [ -n "$idle" ] && [ "$t" -le "$((refresh+300))" ]; then
                    shape_auto "$load"
                    release "$token" || return 1
                    cooldown=$(( $(now)+300 ))
                    current=""
                fi
            fi
            prev=$current
        fi
        pause_auto 16 || break
    done
    return 0
}

case "$action" in
    stop|shutdown)
        [ "$#" = 1 ] || fail "unexpected arguments"
        stop_controller; exit $? ;;
    status)
        [ "$#" = 1 ] || fail "unexpected arguments"
        if [ -e "$state.paused" ]; then echo "auto=paused"
        elif [ -s "$state.auto.pid" ] && read -r pid < "$state.auto.pid" &&
             number "$pid" 1 9999999 && kill -0 "$pid" 2>/dev/null &&
             [ -f "$state.lease" ] && ! flock -n 8 8<"$state.lease"; then
            echo "auto=running pid=$pid"
        else echo "auto=stopped"; fi
        if [ -s "$state" ]; then echo "trial=$(cat "$state")"; else echo "trial=off"; fi
        exit 0 ;;
    auto)
        case "$#:$2" in 1:) ;; 2:--resume) ;; *) fail "auto [--resume]" ;; esac
        claim "$2"
        if [ "$2" = --resume ]; then rm -f "$state.paused" || fail "cannot resume"; fi
        automatic; exit $? ;;
    monitor)
        [ "$#" = 2 ] || [ "$#" = 3 ] || fail "monitor wlN [seconds]"
        seconds=${3-5}
        number "$seconds" 1 120 || fail "invalid duration" ;;
    trial)
        [ "$#" = 5 ] && [ "$5" = --apply ] || fail "trial requires explicit --apply"
        rate=$3; seconds=$4
        number "$rate" 1000 2500000 && number "$seconds" 15 120 || fail "invalid rate or duration"
        claim ;;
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
start_trial || fail "cannot install exclusive trial"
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
