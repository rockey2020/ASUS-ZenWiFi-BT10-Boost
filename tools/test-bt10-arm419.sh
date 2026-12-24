#!/usr/bin/env bash
# Test the firmware's own tc/ip in a disposable offline ARMv7 guest.
# A modern host kernel alone misses 4.19 cls_matchall deletion failures.
set -euo pipefail
if [ "$#" -ne 3 ]; then
    echo "Usage: ARMCC=/path/to/arm-linux-gcc $0 extracted-rootfs static-armhf-busybox linux-image-4.19.0-26-armmp.deb" >&2
    exit 2
fi
: "${ARMCC:?Use the BT10 SDK arm-linux-gcc compiler}"
here=$(cd "$(dirname "$0")" && pwd)
image=$(realpath "$1")
busybox=$(realpath "$2")
kernel=$(realpath "$3")
expected=7e42c5fb0231d51b6971bf09c05e74163a83a3a7f779dd68b42296cbf551b704
echo "$expected  $kernel" | sha256sum -c -
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"
dpkg-deb -x "$kernel" env
mkdir -p root/{dev,sys,tmp,run,proc,lib,usr/sbin,bin,mods}
install -m755 "$busybox" root/bin/busybox
ln -s busybox root/bin/sh
cp -L "$image"/usr/sbin/{ip,tc} root/usr/sbin/
cp -L "$image"/lib/{libm.so.6,libc.so.6,libdl.so.2,ld-linux.so.3} root/lib/
for module in act_mirred cls_matchall cls_u32 ifb sch_cake sch_fq sch_htb sch_ingress sch_netem sch_sfq sch_tbf veth sch_fq_codel; do
    cp "$(find env/lib/modules -name "$module.ko")" root/mods/
done
for t in sqm sqm-policy; do
    "$ARMCC" -O2 -Wall -Wextra -Werror "$here/test-bt10-$t.c" -o "root/bin/test-$t"
done
cat > root/init <<'INIT'
#!/bin/sh
export PATH=/bin
/bin/busybox mount -t devtmpfs devtmpfs /dev || exit 1
exec </dev/console >/dev/console 2>&1
/bin/busybox --install -s /bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t tmpfs tmpfs /run
mount -t tmpfs tmpfs /tmp
uname -a
/usr/sbin/ip -V
/usr/sbin/tc -V
for m in /mods/*.ko; do insmod "$m" || exit 1; done
test-sqm && test-sqm-policy --netns && echo 'BT10 ARM419 PASS'
poweroff -f
INIT
chmod 755 root/init
(cd root && find . -print0 | cpio --quiet --null -o -H newc --owner=0:0) > ramfs
timeout 480 qemu-system-arm -M virt,highmem=off -cpu cortex-a15 -m 384 -nic none \
    -no-reboot -nographic -monitor none -kernel env/boot/vmlinuz-4.19.0-26-armmp \
    -initrd ramfs -append 'console=ttyAMA0 rdinit=/init panic=1 quiet' | tee result.log
grep -q '^BT10 ARM419 PASS' result.log
if grep -E 'Assertion|RTNETLINK answers|Kernel panic|BUG: ' result.log; then exit 1; fi
