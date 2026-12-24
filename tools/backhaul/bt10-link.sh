#!/bin/sh
# BT10: query one known peer on one local link. All counters are raw.
LC_ALL=C
export LC_ALL
usage() {
    echo 'Usage: sh bt10-link.sh IFNAME PEER_MAC [interval_s=5 [samples=3]] (1-30 s, 1-60 samples)' >&2
    exit 2
}
[ "$#" -ge 2 ] && [ "$#" -le 4 ] || usage
dev=$1 peer=$2 step=${3-5} left=${4-3}
case "$dev" in wl[0-9]|wl[0-9].[0-9]|eth[0-9]) ;; *) usage ;; esac
case "$peer" in ??:??:??:??:??:??) ;; *) usage ;; esac
case "$peer" in *[!0-9A-Fa-f:]*|*::*|:*|*:|00:00:00:00:00:00|?[13579bBdDfF]:*) usage ;; esac
case "$step" in [1-9]|[12][0-9]|30) ;; *) usage ;; esac
case "$left" in [1-9]|[1-5][0-9]|60) ;; *) usage ;; esac

echo 'epoch_s,chan,tx_pkts_total,tx_pkts_retries,tx_pkts_retry_exhausted,tx_pkts_retried,status'
while [ "$left" -gt 0 ]; do
    ts=$(date +%s) || exit 1
    ch=$(wl -i "$dev" chanspec 2>/dev/null) || ch=''
    sta=$(wl -i "$dev" sta_info "$peer" 2>/dev/null) || sta=''
    # Accept only a single channel token and named decimal fields, never driver text.
    {
        printf '%s\n' "$ch" | awk '
            NR == 1 && $1 ~ /^([256]g)?[0-9]+([lu]|\/(20|40|80|160|320)(-[0-9]+)?)?$/ &&
              (NF == 1 || (NF == 2 && $2 ~ /^\(0x[0-9a-fA-F]+\)$/)) { c=$1 }
            END { print (NR == 1 ? c : "") }'
        printf '%s\n' "$sta"
    } | awk -v t="$ts" '
        function issue(s) { state = (state == "" ? s : state "+" s) }
        BEGIN {
            idx["tx total pkts sent"]=1; idx["tx pkts retries"]=2
            idx["tx pkts retry exhausted"]=3; idx["tx data pkts retried"]=4
        }
        NR == 1 { chan=$0; if (chan == "") issue("chan_missing"); next }
        {
            sub(/^[[:space:]]+/, ""); sub(/[[:space:]]+$/, "")
            if ($0 ~ /^\[VER [0-9]+\] STA / && ++headers > 1) dup=1
            if (tolower($0) ~ /^link[ _]id( is)?[ :=]/ && ++links > 1) dup=1
            pos=index($0,":"); key=substr($0,1,pos-1)
            if (!(key in idx)) next
            i=idx[key]; if (++seen[i] > 1) dup=1
            v=substr($0,pos+1); sub(/^[[:space:]]+/, "", v)
            if (v ~ /^[0-9]+$/ && length(v)<=10 && v+0<=4294967295) { a[i]=v; n++ }
        }
        END {
            if (dup) { issue("ambiguous"); for (i=1;i<=4;i++) a[i]="" }
            else if (!n) issue("sta_missing")
            else if (n<4) issue("partial")
            printf "%s,%s,%s,%s,%s,%s,%s\n",t,chan,a[1],a[2],a[3],a[4],(state == "" ? "ok" : state)
        }' || exit 1
    left=$((left - 1))
    [ "$left" -eq 0 ] || sleep "$step" || exit 1
done
