#!/bin/sh
# BT10 access and backhaul field check. Two private LAN endpoints, no changes, no privilege required.
# sh mac-link.sh          1 Hz / 4 Hz / 1 Hz to primary, ~5 min
# sh mac-link.sh pair     near-simultaneous primary + mesh node for ~2 min
# Example: BT10_ROUTER=192.168.50.1 BT10_NODE=192.168.50.55 sh mac-link.sh pair
set -eu
export LC_ALL=C
umask 077
fail() { printf '%s\n' "$*" >&2; exit 1; }
[ "$#" -le 1 ] || fail 'Usage: sh mac-link.sh [pair]'
case "${1-}" in ''|pair) ;; *) fail 'Usage: sh mac-link.sh [pair]' ;; esac
primary=${BT10_ROUTER-}
node=${BT10_NODE-}
private4() {
    printf '%s\n' "$1" | awk -F. '
    NR != 1 || NF != 4 {bad=1;next}
    {for (i=1;i<=4;i++) if ($i !~ /^(0|[1-9][0-9]?[0-9]?)$/ || $i+0>255) bad=1
     lan=($1==10 || ($1==172 && $2>=16 && $2<=31) || ($1==192 && $2==168))
     if ($4==0 || $4==255) bad=1}
    END{exit (bad || !lan)}'
}
private4 "$primary" || fail 'Use a private, unicast LAN IPv4 address.'
if [ "${1-}" = pair ]; then
    private4 "$node" && [ "$node" != "$primary" ] || fail 'Second IP must be a different private LAN address.'
fi
command -v ping >/dev/null 2>&1 || fail 'ping not found'
case $(uname -s) in
    Darwin) timeout=2000; first=0 ;;
    Linux) timeout=2; first=1 ;;
    *) fail 'Requires macOS ping or Linux iputils ping.' ;;
esac
out=$(mktemp -d "$PWD/bt10-field.XXXXXX") || fail 'Use a writable directory.'
echo "Output: $out"
echo 'phase,target,start_epoch,sent,received,loss_pct,mean_ms,stddev_ms,p50_ms,p95_ms,p99_ms,max_ms,gt20ms,gt50ms,mean_adjacent_delta_ms' >"$out/summary.csv"
run_ping() {
    # Never save host addresses or command diagnostics. A failed ping must not become a zero-latency result.
    ping -n -i "$2" -c "$3" -W "$timeout" "$1" 2>/dev/null |
    awk -v base="$4" -v n="$3" -v start="$5" -v phase="$6" -v target="$7" -v first="$first" '
    function pct(p, i){i=int(p*m/100);if (i*100 < p*m) i++; return a[i]}
    BEGIN {print "seq,rtt_ms" > (base ".csv")}
    /^[0-9]+ packets transmitted,/ {sent=$1;received=$4;done=1;next}
    /bytes from/ && /icmp_seq=/ && /time=/ {
        if ($0 ~ /DUP/) next
        s=$0; sub(/^.*icmp_seq=/,"",s);sub(/[^0-9].*$/,"",s)
        v=$0; sub(/^.*time=/,"",v);sub(/ .*/,"",v)
        if(s !~ /^[0-9]+$/ || v !~ /^[0-9]+([.][0-9]+)?$/ || s+0<first || s+0>=first+n || (s in r)) next
        r[s]=v+0
    }
    END{
        if (!done || sent!=n || received !~ /^[0-9]+$/) exit 2
        for (k=first;k<first+n;k++){
            print (k-first+1) "," (k in r ? r[k] : "NA") > (base ".csv")
            if(!(k in r)) continue
            val=r[k];sum+=val;squares+=val*val;over20+=(val>20);over50+=(val>50)
            if((k-1) in r){x=val-r[k-1];delta+=(x<0 ? -x : x);pairs++}
            m++;for(j=m;j>1 && a[j-1]>val;j--)a[j]=a[j-1];a[j]=val
        }
        if(m+0!=received+0)exit 3
        printf "%s,%s,%s,%d,%d,%.2f,",phase,target,start,sent,m,100*(sent-m)/sent
        if(!m){print "NA,NA,NA,NA,NA,NA,0,0,NA";exit}
        variance = squares/m-(sum/m)^2; printf "%.3f,%.3f,%.3f,%.3f,%.3f,%.3f,%d,%d,%s\n",sum/m,sqrt(variance>0?variance:0),pct(50),pct(95),pct(99),a[m],over20,over50,(pairs?sprintf("%.3f",delta/pairs):"NA")
    }' >"$4.row"
}
phase() {
    name=$1
    echo "$name   $2 s x $3"
    ts=$(date +%s)
    run_ping "$primary" "$2" "$3" "$out/$name-router" "$ts" "$name" router &
    p1=$!
    if [ "$name" = PAIR ]; then
        run_ping "$node" "$2" "$3" "$out/$name-node" "$ts" "$name" node &
        p2=$!
    fi
    err=0
    wait "$p1" || err=1
    if [ "$name" = PAIR ]; then wait "$p2" || err=1; fi
    if [ "$err" = 1 ]; then echo "Incomplete $name. Check ping permissions, routing and output format." >&2; return 1; fi
    cat "$out/$name-router.row" >>"$out/summary.csv"
    if [ "$name" = PAIR ]; then cat "$out/$name-node.row" >>"$out/summary.csv"; fi
}

if [ "${1-}" = pair ]; then
    phase PAIR 1 120 || fail 'Dual measurement incomplete.'
    paste -d, "$out/PAIR-router.csv" "$out/PAIR-node.csv" | awk -F, '
    BEGIN{print "seq,router_ms,node_ms"}
    NR>1{if($1!=$3||$1!=NR-1||NF!=4) exit 1;print $1 "," $2 "," $4}
    END{if(NR!=121)exit 1}' >"$out/paired.csv"
    echo 'paired.csv aligns probe index, not exact send timestamps. NA = no reply observed.'
else
    phase A1 1 100 || fail 'First run incomplete.'
    fast=ok
    phase B 0.25 400 || fast=unavailable
    phase A2 1 100 || fail 'Final run incomplete.'
    if [ "$fast" != ok ]; then echo 'B unavailable. Use A1/A2 only. Do not use sudo.' >&2; fi
fi
cat "$out/summary.csv"
