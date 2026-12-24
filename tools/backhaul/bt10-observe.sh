#!/bin/sh
# Local, read-only BT10 snapshots. No scans, counter clears or network probes.
LC_ALL=C
export LC_ALL
usage() {
  echo 'sh bt10-observe.sh IFNAME [samples=1 [peer_MLD_MAC]]' >&2
  exit 2
}
[ "$#" -ge 1 ] && [ "$#" -le 3 ] || usage
iface=$1
left=${2-1}
peer=${3-}
case "$iface" in wl[0-9]|wl[0-9].[0-9]|eth[0-9]) ;; *) usage ;; esac
case "$left" in [1-9]|[1-5][0-9]|60) ;; *) usage ;; esac
if [ -n "$peer" ]; then
  case "$peer" in ??:??:??:??:??:??) ;; *) usage ;; esac
  case "$peer" in *[!0-9A-Fa-f:]*|*::*|:*|*:|00:00:00:00:00:00|?[13579bBdDfF]:*) usage ;; esac
fi
for key in re_mode mld_enable mld0_numlinks smarthaul_enable smart_haul_enable sh_algo_type sh_algo_stop sh_algo_min_cnt sh_algo_cycle_ms sh_algo_retry sh_algo_disable_band sh_algo_anchor_band amas_adtbw_unit acs_version acs_disable wl0_bw wl1_bw wl2_bw wl0_nband wl1_nband wl2_nband qos_enable qos_type TM_EULA wl0_chanspec wl1_chanspec wl2_chanspec; do
  v=$(nvram get "$key" 2>/dev/null) || v=unknown
  case "$v" in '') v=unset_or_empty ;; unknown) ;; *[!0-9g/lLuU.-]*) v=unsupported ;; esac
  printf 'config %s=%s\n' "$key" "$v"
done
for key in acs_ifnames mld0_ifnames wl_ifnames wl0_ifname wl1_ifname wl2_ifname; do
  nvram get "$key" 2>/dev/null | awk -v key="$key" '
    {for (i=1;i<=NF;i++) if ($i ~ /^(wl|eth)[0-9]+([.][0-9]+)?$/) out=out (out?" ":"") $i}
    END{print "interfaces",key,(out?out:"unset_or_unrecognized")}'
done
for process in smarthaul acsd2 amas_adtbw amas_bhctrl amas_wlcconnect; do
  if ! command -v pidof >/dev/null 2>&1; then running=unknown
  elif pidof "$process" >/dev/null 2>&1; then running=seen
  else running=not_seen
  fi
  echo "process $process $running"
done
while [ "$left" -gt 0 ]; do
  echo "sample $(date +%s) $iface"
  wl -i "$iface" chanspec 2>/dev/null | awk '
    NR==1 && $1 ~ /^([256]g)?[0-9]+([lu]|\/(20|40|80|160|320)(-[0-9]+)?)?$/ {print "channel",$1; ok=1}
    END {if(!ok)print "channel unknown"}'
  if [ -n "$peer" ]; then
    # Match the exact MLD. Emit only masks and link numbers, never a peer list.
    wl -i "$iface" mlo info 2>/dev/null | awk -v peer="$peer" '
    BEGIN{peer=tolower(peer);link="?"}
    /MLD[0-9]+::/ {which=0; link="?"}
    /link[0-9]+: wl[0-9]+/ {which=0;match($0,/link[0-9]+: wl[0-9]+/);link=substr($0,RSTART,RLENGTH);print "radio",link}
    /MLO SCB:/ {which=0}
    /\/MLD-/ {
       link="?"
       if(match($0,/associated to link[0-9]+/)){link=substr($0,RSTART+14,RLENGTH-14)}
       which=index(tolower($0),"/mld-" peer " ")>0
       if(which && match($0,/associated to link[0-9]+ active_link_map 0x[0-9a-fA-F]+ assoc_link_bmp 0x[0-9a-fA-F]+/))
         print "peer",substr($0,RSTART,RLENGTH)
    }
    which && match($0,/Tid Map: 0x[0-9a-fA-F]+\[uplink\]\/0x[0-9a-fA-F]+\[downlink\]/) {
       print "reported",link,substr($0,RSTART,RLENGTH); n++
    }
    END{if(!n)print "peer_tid unknown"}'
  fi
  tc -s qdisc show dev "$iface" 2>/dev/null | awk '
    /^qdisc / {print "qdisc",$2,$3;seen=1}
    $1=="Sent" && $2~/^[0-9]+$/ && $3=="bytes"{print "qdisc_bytes",$2,"pkts",$4,"drops",$7}
    $1=="backlog"{print "backlog",$2,$3}
    END{if(!seen)print "qdisc unknown"}'
  if [ -r /proc/net/dev ]; then
    awk -v d="$iface" '{sub(/^[ \t]+/,""); if ($1==d ":") {print "netdev rx_bytes",$2,"rx_drop",$5,"tx_bytes",$10,"tx_drop",$13; found=1}}
      END {if(!found)print "netdev unknown"}' /proc/net/dev
  fi
  if [ -r /proc/net/softnet_stat ]; then
    awk 'NF>=3 {print "softnet_hex cpu" NR-1,"processed",$1,"drops",$2,"time_squeeze",$3}' /proc/net/softnet_stat
  fi
  if [ -r /proc/interrupts ]; then
    awk '/crossbow_socket|dhd|d11|wl[0-9]|m2m[0-9]/{printf "irq %s",$1;for(i=2;i<=NF && $i~/^[0-9]+$/;i++) printf " %s",$i;print ""}' /proc/interrupts
  fi
  left=$((left-1))
  [ "$left" -eq 0 ] || sleep 5
done
