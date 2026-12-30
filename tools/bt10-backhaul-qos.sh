#!/bin/sh
# BT10 CAP/RE adaptive egress and RE-only manual trials. No NVRAM writes or changes to global QoS/acceleration.
set -f
umask 077
export LC_ALL=C
state=/var/run/bt10-backhaul-qos
net=/sys/class/net
action=$1
daemon=/usr/sbin/bt10-bhd

usage() {
    echo "Usage: $0 monitor wlN [seconds]  (passive, default 5)"
    echo "       $0 trial wlN rate_kbit seconds --apply"
    echo "       $0 auto [--resume]  (foreground, normally started by rc)"
    echo "       $0 status | stop | shutdown"
    echo "Stop pauses auto until reboot or --resume. rc uses shutdown without pausing."
    echo "Trial: 1000..10000000 kbit/s, 15..120 seconds, probes private LAN gateway."
    echo "Manual trial requires traffic, one forwarding wireless STA and no existing QoS."
    echo "Auto monitors eligible CAP and RE links and yields to existing egress queues."
}
fail() { echo "bt10-backhaul-qos: $*" >&2; exit 1; }
valid_if() { case "$1" in wl[012]) return 0 ;; *) return 1 ;; esac; }
number() {
    case "$1" in ''|0*|*[!0-9]*) return 1 ;; esac
    [ "${#1}" -le 8 ] && [ "$1" -ge "$2" ] && [ "$1" -le "$3" ]
}
now() { awk '{print int($1)}' /proc/uptime; }

is_valid_unicast_mac() {
    case "$1" in 00:00:00:00:00:00) return 1 ;; esac
    printf '%s\n' "$1" | awk -F: '
      NR == 1 && NF == 6 && $1 ~ /^[0-9A-F][02468ACE]$/ {
        ok = 1
        for (i = 2; i <= 6; i++)
          if ($i !~ /^[0-9A-F][0-9A-F]$/) ok = 0
      }
      END { exit (NR == 1 && ok ? 0 : 1) }
    '
}

# Read-only per-BSS AP mode check: on APSTA radios `wl ap` can return
# radio-wide 1 even when BSS 0 (wlN) is STA. Disambiguate AP vs STA strictly
# fail-closed via cur_etheraddr, bssid, and line-anchored status output.
bss_ap_mode() {
    local mode raw_self self bssid_out bssid st st_kind
    mode=$(wl -i "$1" ap 2>/dev/null) || return 1
    case "$mode" in
        0) echo 0; return 0 ;;
        1)
            raw_self=$(wl -i "$1" cur_etheraddr 2>/dev/null) || return 1
            self=$(printf '%s\n' "$raw_self" | awk '
              NR == 1 && ((NF == 2 && $1 == "cur_etheraddr") || NF == 1) { m = toupper($NF) }
              END { if (NR == 1 && m != "") print m; else exit 1 }
            ') || return 1
            is_valid_unicast_mac "$self" || return 1

            if bssid_out=$(wl -i "$1" bssid 2>/dev/null); then
                bssid=$(printf '%s\n' "$bssid_out" | awk '
                  NR == 1 && NF == 1 { m = toupper($1) }
                  END { if (NR == 1 && m != "") print m; else exit 1 }
                ') || return 1
                if [ "$bssid" != "00:00:00:00:00:00" ]; then
                    is_valid_unicast_mac "$bssid" || return 1
                    if [ "$bssid" = "$self" ]; then
                        echo 1; return 0
                    fi
                    echo 0; return 0
                fi
            fi

            st=$(wl -i "$1" status 2>/dev/null) || return 1
            [ -n "$st" ] || return 1
            st_kind=$(printf '%s\n' "$st" | awk -v self="$self" '
              /^Not associated\.($| Last associated with )/ { not_assoc++ }
              /^BSSID:[[:space:]]*/ {
                s = $0
                sub(/^BSSID:[[:space:]]*/, "", s)
                sub(/[[:space:]].*$/, "", s)
                bssid_val = toupper(s)
                bssid_cnt++
              }
              END {
                if (not_assoc == 1 && bssid_cnt == 0 && NR == 1)
                  print "STA"
                else if (not_assoc == 0 && bssid_cnt == 1 && bssid_val == self)
                  print "AP"
                else
                  exit 1
              }
            ') || return 1
            case "$st_kind" in
                STA) echo 0; return 0 ;;
                AP) echo 1; return 0 ;;
                *) return 1 ;;
            esac ;;
        *) return 1 ;;
    esac
}

# Only a single unambiguous forwarding wireless STA on the LAN bridge.
# Allows multi-link MLO when auxiliary STA radios have distinct BSSIDs and
# are not independently forwarding on br0.
role() {
    local names phy i mode bssid status target_bssid="" extra="" mlo_ok=0
    [ "$(nvram get productid)" = BT10 ] && [ "$(nvram get re_mode)" = 1 ] || return 1
    names=$(nvram get sta_ifnames) || return 1
    phy=$(nvram get sta_phy_ifnames) || return 1
    case " $phy " in *" dpsta "*) return 1 ;; *" $dev "*) ;; *) return 1 ;; esac
    [ "$(cat "$net/br0/brif/$dev/state")" = 3 ] || return 1
    [ "$(nvram get mld_enable 2>/dev/null)" = 1 ] && mlo_ok=1
    for i in $names; do
        valid_if "$i" || return 1
        mode=$(bss_ap_mode "$i") || return 1
        case "$mode" in 1) continue ;; 0) ;; *) return 1 ;; esac
        # wl returns an error for the unassociated standby STAs that are
        # also present in sta_ifnames. Require positive confirmation.
        if ! bssid=$(wl -i "$i" bssid 2>/dev/null); then
            [ "$i" != "$dev" ] || return 1
            status=$(wl -i "$i" status 2>/dev/null) || return 1
            printf '%s\n' "$status" | awk '
              NR == 1 && /^Not associated\.($| Last associated with )/ { ok = 1 }
              END { exit (NR == 1 && ok ? 0 : 1) }
            ' || return 1
            continue
        fi
        bssid=$(printf '%s\n' "$bssid" | awk '
          NR == 1 && NF == 1 { m = toupper($1) }
          END { if (NR == 1 && m != "") print m; else exit 1 }
        ') || return 1
        case "$bssid" in 00:00:00:00:00:00) [ "$i" != "$dev" ] && continue || return 1 ;; esac
        is_valid_unicast_mac "$bssid" || return 1
        if [ "$i" = "$dev" ]; then
            target_bssid=$bssid
        else
            # Reject a second forwarding STA or non-MLO multi-radio association.
            [ "$mlo_ok" = 1 ] || return 1
            if [ -r "$net/br0/brif/$i/state" ] && [ "$(cat "$net/br0/brif/$i/state")" = 3 ]; then
                return 1
            fi
            case " $extra " in *"=$bssid "*) return 1 ;; esac
            extra="$extra $i=$bssid"
        fi
    done
    [ -n "$target_bssid" ] || return 1
    case " $extra " in *"=$target_bssid "*) return 1 ;; esac
    if [ -n "$extra" ]; then
        echo "${dev}=${target_bssid}${extra}"
    else
        echo "$target_bssid"
    fi
}

# Refuse explicit handles, multi-queue hierarchies, clsact and ingress.
plain() {
    local q
    q=$(tc qdisc show dev "$1") || return 1
    echo "$q" | awk '
      NR == 1 && $1 == "qdisc" && ($2 == "fq" || $2 == "fq_codel" || $2 == "pfifo_fast" || $2 == "noqueue") &&
          $3 == "0:" && $4 == "root" {kind=$2}
      END { if (NR != 1 || !kind) exit 1; print kind }'
}
# Manual fixed-rate trials retain their stricter legacy checks. The adaptive
# daemon checks the live egress hierarchy and never edits other interfaces.
no_qos() {
    local i key value vifs
    [ "$(nvram get qos_enable)" = 0 ] || return 1
    plain br0 >/dev/null || return 1
    for key in rog_enable rb_enable re_rb_enable; do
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
    local bytes stats t scope
    scope=${2:-root}
    t=$(now) || return 1
    bytes=$(cat "$net/$dev/statistics/tx_bytes") || return 1
    stats=$(tc -s qdisc show dev "$dev") || return 1
    echo "$stats" | awk -v tx="$bytes" -v kind="$1" -v scope="$scope" -v t="$t" '
      /^qdisc / {pick=($2 == kind && ((scope=="leaf" && $3=="b711:" && $4=="parent" && $5=="b710:1") ||
                (scope!="leaf" && $3=="0:" && $4=="root"))); next}
      pick && $1=="Sent" && $2~/^[0-9]+$/ && $3=="bytes" {sent=$2; n++; pick=0}
      END {if(tx !~ /^[0-9]+$/ || t !~ /^[0-9]+([.][0-9]+)?$/ || n!=1) exit 1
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
         if($3=="0:" && ($2=="fq" || $2=="fq_codel" || $2=="pfifo_fast" || $2=="noqueue")) kind=$2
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
    [ ! -s "$state" ] || return 1
    if [ -x "$daemon" ]; then "$daemon" cleanup || return 1; fi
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

case "$action" in
    recover)
        [ "$#" = 1 ] || fail "unexpected arguments"
        exec 8>"$state.lease" || exit 1
        flock -n 8 || exit 0
        [ -e "$state.recover" ] || exit 0
        exec "$daemon" cleanup ;;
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
            if [ -s "$state.status" ]; then cat "$state.status"; fi
        else echo "auto=stopped"; fi
        if [ -e "$state.recover" ] && flock -n 8 8<"$state.lease"; then echo "cleanup=pending"; fi
        if [ -s "$state" ]; then echo "trial=$(cat "$state")"; else echo "trial=off"; fi
        exit 0 ;;
    auto)
        case "$#:$2" in 1:) ;; 2:--resume) ;; *) fail "auto [--resume]" ;; esac
        claim "$2"
        if [ "$2" = --resume ]; then rm -f "$state.paused" || fail "cannot resume"; fi
        [ ! -e "$state.paused" ] && [ ! -e "$state.suspend" ] || exit 0
        [ "$(nvram get productid)" = BT10 ] && [ "$(nvram get bt10_bh_qos)" = 1 ] || exit 0
        # Keep fd 8 and the published PID across exec. The worker checks both.
        exec "$daemon" run ;;
    monitor)
        [ "$#" = 2 ] || [ "$#" = 3 ] || fail "monitor wlN [seconds]"
        seconds=${3-5}
        number "$seconds" 1 120 || fail "invalid duration" ;;
    trial)
        [ "$#" = 5 ] && [ "$5" = --apply ] || fail "trial requires explicit --apply"
        rate=$3; seconds=$4
        number "$rate" 1000 10000000 && number "$seconds" 15 120 || fail "invalid rate or duration"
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
    first=$(snapshot fq_codel leaf) || fail "missing trial counters"
    avg=$(probe) || fail "gateway packet loss"
    last=$(snapshot fq_codel leaf) || fail "missing trial counters"
    guard || fail "role, gateway or QoS changed"
    echo "avg_ms=$avg"
    awk -v a="$avg" -v b="$baseline" 'BEGIN {exit (a>b*2+5 || a>b+20)}' || fail "RTT regression"
    measure "$first" "$last" fq_codel "$minimum" >/dev/null || fail "throughput drop or qdisc bypass"
done
