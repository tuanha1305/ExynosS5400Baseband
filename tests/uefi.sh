#!/bin/sh
# Run from the repository root. Ubuntu qemu-efi-aarch64 2024.02, QEMU 8.2.
set -eu
firmware=${AAVMF:-/usr/share/qemu-efi-aarch64/QEMU_EFI.fd}
efi_dir=${1:-build/uefi}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/esp/EFI/BOOT"

run_efi() {
    cp "$efi_dir/$1.efi" "$tmp/esp/EFI/BOOT/BOOTAA64.EFI"
    expected=$2
    shift 2
    result=0
    timeout 12s qemu-system-aarch64 -nodefaults -machine virt -cpu cortex-a72 -m 512M \
        -display none -serial stdio -bios "$firmware" -no-reboot \
        -drive "if=none,file=fat:ro:$tmp/esp,format=raw,readonly=on,id=esp" \
        -device virtio-blk-pci,drive=esp "$@" >"$tmp/log" 2>&1 || result=$?
    # The application returns to the firmware menu, so timeout is normal.
    if [ "$result" != 124 ] || ! grep -aE "$expected" "$tmp/log"; then
        cat "$tmp/log" >&2
        exit 1
    fi
}

run_efi fixture 'Stallion fixture PASS' -device ramfb
run_efi probe 'Stallion GOP 800x600 stride-px=800 format=1' -device ramfb
grep -aE 'bytes=[1-9][0-9]* UNSUPPORTED' "$tmp/log"
run_efi probe 'Stallion GOP unavailable or ambiguous'
if [ -f "$efi_dir/StallionReview.efi" ]; then
    run_efi StallionReview 'Stallion review: (incompatible DTB|no valid EFI DTB)'
fi
