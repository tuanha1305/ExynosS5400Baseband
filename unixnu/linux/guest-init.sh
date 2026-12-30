#!/bin/bash
# Use the pinned Linux toolchain's ld64 ad-hoc signer for our test guest.
set -euo pipefail
export PATH=/opt/unixnu-linux/CommandLineTools/usr/bin:$PATH
port=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$port/build/guest-init"
cd "$port/build/guest-init"

build_init() {
    local name=$1
    shift
    clang -target arm64-apple-ios17.0 "$@" -c "$port/boot/guest-init.S" -o "$name.o"
    ld -arch arm64 -static -e _start -platform_version ios 17.0 17.0 \
        -version_load_command -no_uuid -adhoc_codesign -o "$name" "$name.o"
    sha256sum "$name"
    nm "$name"
}

build_init guest-init
if [[ ${1:-} == apfs ]]; then
    build_init apfs-init -DSTALLION_APFS
    build_init volume-init -DSTALLION_APFS -DSTALLION_BOOT_DATA
    build_init file-init -DSTALLION_APFS -DSTALLION_BOOT_DATA -DSTALLION_APFS_FILE
    build_init system-init -DSTALLION_APFS -DSTALLION_BOOT_DATA -DSTALLION_APFS_FILE -DSTALLION_SYSTEM_DATA
fi
