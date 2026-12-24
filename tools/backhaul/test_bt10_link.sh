#!/bin/sh
# Run with sh /path/to/test_bt10_link.sh. No router or wireless tools required.
set -eu
umask 077
here=$(CDPATH= cd -P "$(dirname "$0")" && pwd)
tmp=$(mktemp -d "${TMPDIR:-/tmp}/bt10-link.XXXXXXXX")
trap 'rm -rf "$tmp"' EXIT
trap 'exit 1' HUP INT TERM
fail() { echo "FAIL $1" >&2; exit 1; }

# The child sees only this directory. A missing mock cannot fall back to a real wl.
for tool in awk date sleep; do ln -s "$(command -v "$tool")" "$tmp/$tool"; done
export CALLS="$tmp/calls"
cat >"$tmp/wl" <<'MOCK'
#!/bin/sh
printf '%s\n' "$*" >>"$CALLS"
echo 'private-ssid' >&2
case "$3" in
    chanspec) printf '%s\n' "$CHAN" ;;
    sta_info) printf '%s\n' "$STA"; exit "$RC" ;;
    *) exit 99 ;;
esac
MOCK
chmod 700 "$tmp/wl"
peer=02:11:22:33:44:55
run() {
    : >"$CALLS"
    PATH="$tmp" /bin/sh "$here/bt10-link.sh" "$@" >"$tmp/out" 2>"$tmp/err"
}
sample() {
    export CHAN="$2" STA="$3" RC="$4"
    run wl1 "$peer" 1 1 || fail "$1"
    [ ! -s "$tmp/err" ] || fail "$1 stderr"
    [ "$(cat "$CALLS")" = "-i wl1 chanspec
-i wl1 sta_info $peer" ] || fail "$1 calls"
    awk -v row="$5" '
        NR==1 && $0=="epoch_s,chan,tx_pkts_total,tx_pkts_retries,tx_pkts_retry_exhausted,tx_pkts_retried,status" { header=1 }
        NR==2 && sub(/^[0-9]+,/, "") && $0==row { data=1 }
        END { exit !(NR==2 && header && data) }
    ' "$tmp/out" || fail "$1 csv"
}
reject() {
    name=$1; shift
    rc=0
    run "$@" || rc=$?
    [ "$rc" -eq 2 ] && [ ! -s "$CALLS" ] && [ ! -s "$tmp/out" ] || fail "$name"
}

ch='6g37/320-1 (0x7001)'
sta="[VER 8] STA $peer:
 SSID: private-ssid
 tx total pkts: 991
 tx total pkts sent: 4294967211
 tx pkts retries: 3
 tx pkts retry exhausted: 0
 tx data pkts retried: 2"
sample valid "$ch" "$sta" 0 '6g37/320-1,4294967211,3,0,2,ok'
sample repeated "$ch" "$sta
 tx pkts retries: 5" 0 '6g37/320-1,,,,,ambiguous'
sample multi_sta "$ch" "$sta
[VER 8] STA 02:00:00:00:00:01:" 0 '6g37/320-1,,,,,ambiguous'
sample negative 11 "$(printf '%s\n' "$sta" | sed 's/retries: 3/retries: -1/')" 0 '11,4294967211,,0,2,partial'
sample bad_chan private-ssid "$sta" 0 ',4294967211,3,0,2,chan_missing'
sample driver_error 48/160 "$sta" 1 '48/160,,,,,sta_missing'
sample unsupported '48/160
private-ssid' 'not supported' 0 ',,,,,chan_missing+sta_missing'
reject option wl1 -h
reject multicast wl1 01:11:22:33:44:55
reject interval wl1 "$peer" 31
reject count wl1 "$peer" 1 0
reject interface 'wl1;' "$peer"
echo 'PASS 7 mock wl cases and 5 invalid argument cases'
