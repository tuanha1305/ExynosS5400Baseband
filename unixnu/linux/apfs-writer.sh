#!/bin/bash
# Run only inside the private build directory created by apfs.sh.
set -euo pipefail
kernel=6.8.0-31-generic
pin=84d02be3d0d9cbbd38cbd1b71866dd275c1427a4
test "$(uname -m)" = x86_64
test -f data.img && test ! -L data.img || exit 1
test "$(stat -c %s data.img)" = 134217728
mkdir writer
cd writer
apt-get download "linux-image-$kernel" "linux-modules-$kernel"
for deb in *.deb; do dpkg-deb -x "$deb" guest; done
git init -q fs
git -C fs fetch -q --depth 1 https://github.com/linux-apfs/linux-apfs-rw.git "$pin"
git -C fs checkout -q --detach "$pin"
test "$(git -C fs rev-parse HEAD)" = "$pin"
make -C fs -j4 KERNELRELEASE="$kernel"

mkdir -p root/{bin,dev,proc,sys,mnt}
cp "$(command -v busybox)" root/bin/busybox
cp fs/apfs.ko root/
zstd -qd "guest/lib/modules/$kernel/kernel/lib/libcrc32c.ko.zst" -o root/libcrc32c.ko
head -c 8193 /dev/urandom >root/stallion.bin
cat >root/init <<'INIT'
#!/bin/busybox sh
set -eu
/bin/busybox --install -s /bin
export PATH=/bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
insmod /libcrc32c.ko
insmod /apfs.ko
test -b /dev/vda
mount -t apfs -o readwrite,cknodes,nodev,nosuid,noexec /dev/vda /mnt
mkdir /mnt/dev
cp /stallion.bin /mnt/stallion.bin
sync
umount /mnt
mount -t apfs -o ro,cknodes,nodev,nosuid,noexec /dev/vda /mnt
cmp /stallion.bin /mnt/stallion.bin
umount /mnt
echo STALLION_FILE_VERIFIED
poweroff -f
INIT
chmod 755 root/init
(cd root && find . -print0 | cpio --null -o -H newc --quiet) >initrd
# The only writable device is a disposable copy of the freshly formatted image.
cp --sparse=always ../data.img files.img
if ! timeout -k 2 60 qemu-system-x86_64 -machine pc,accel=tcg -cpu max -m 512M -smp 1 \
    -nodefaults -display none -serial stdio -monitor none -no-reboot -nic none \
    -kernel "guest/boot/vmlinuz-$kernel" -initrd initrd \
    -append "quiet console=ttyS0 panic=1" -drive if=virtio,format=raw,file=files.img </dev/null >writer.log 2>&1 ||
    ! grep -q '^STALLION_FILE_VERIFIED' writer.log; then
    tail -50 writer.log >&2
    exit 1
fi
../apfsck/apfsck files.img
sha256sum files.img root/stallion.bin
