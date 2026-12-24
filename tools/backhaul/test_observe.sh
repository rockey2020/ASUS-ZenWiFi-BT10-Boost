#!/bin/sh
set -eu
here=$(CDPATH= cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
# Mocks are the only available wireless and configuration commands.
for app in date awk; do ln -s "$(command -v "$app")" "$tmp/$app"; done
cat >"$tmp/wl" <<'WL'
#!/bin/sh
case "$*" in
  "-i wl0 chanspec") echo '6g37/320-1 (0x7001)' ;;
  "-i wl0 mlo info") cat <<'END'
MLD0:: nlink 2 MLD 02:11:22:33:44:55 ENAB: 1
link0: wl0 bsschg 0 addr private mode private
MLO SCB: 04:00:00:00:00:00/MLD-02:01:02:03:04:05 aid 2 amt_idx 0 associated to link0 active_link_map 0x3 assoc_link_bmp 0x3
 Tid Map: 0xff[uplink]/0xf0[downlink]
MLO SCB: 04:00:00:00:00:00/MLD-02:11:22:33:44:55 aid 3 amt_idx 1 associated to link1 active_link_map 0x3 assoc_link_bmp 0x3
 Tid Map: 0x33[uplink]/0x33[downlink]
END
  ;;
  *) exit 1 ;;
esac
WL
ln -s "$(command -v cat)" "$tmp/cat"
cat >"$tmp/tc" <<'TC'
#!/bin/sh
[ "$*" = '-s qdisc show dev wl0' ] || exit 1
echo "qdisc fq 0: root refcnt 2"
echo " Sent 12345 bytes 48 pkt (dropped 0, overlimits 0 requeues 0)"
echo " backlog 1b 1p requeues 0"
TC
cat >"$tmp/nvram" <<'NV'
#!/bin/sh
[ "$1" = get ] || exit 1
case "$2" in
smart_haul_enable) echo 0 ;;
smarthaul_enable) echo '' ;;
*) echo private ;;
esac
NV
chmod 700 "$tmp/wl" "$tmp/tc" "$tmp/nvram"
run() { PATH=$tmp /bin/sh "$here/bt10-observe.sh" "$@" >"$tmp/result"; }
run wl0 1 02:01:02:03:04:05
grep -Fqx 'reported link0 Tid Map: 0xff[uplink]/0xf0[downlink]' "$tmp/result"
grep -Fqx 'channel 6g37/320-1' "$tmp/result"
grep -Fqx 'config smarthaul_enable=unset_or_empty' "$tmp/result"
grep -Fqx 'config smart_haul_enable=0' "$tmp/result"
grep -Fq 'qdisc_bytes 12345 pkts 48' "$tmp/result"
if grep -Eq 'private|0x33|02:01:|02:11:' "$tmp/result"; then exit 1; fi
run wl0 1 02:00:00:00:00:01
grep -Fqx 'peer_tid unknown' "$tmp/result"
if run wl0 61 2>/dev/null; then exit 1; fi
if run wl0 1 abc 2>/dev/null; then exit 1; fi
if run invalid 1 2>/dev/null; then exit 1; fi
echo 'PASS observer: channel, config, qdisc, matching, redaction, missing peer, limits'
