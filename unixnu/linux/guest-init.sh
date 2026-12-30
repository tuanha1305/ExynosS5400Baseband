#!/bin/bash
# Use the pinned Linux toolchain's ld64 ad-hoc signer for our test guest.
set -euo pipefail
export PATH=/opt/unixnu-linux/CommandLineTools/usr/bin:$PATH
port=$(cd "$(dirname "$0")/../.." && pwd)
mkdir -p "$port/build/guest-init"
cd "$port/build/guest-init"
clang -target arm64-apple-ios17.0 -c "$port/boot/guest-init.S" -o guest-init.o
ld -arch arm64 -static -e _start -platform_version ios 17.0 17.0 \
    -version_load_command -no_uuid -adhoc_codesign -o guest-init guest-init.o
sha256sum guest-init
nm guest-init
if [[ ${1:-} == apfs ]]; then
    clang -target arm64-apple-ios17.0 -DSTALLION_APFS -c "$port/boot/guest-init.S" -o apfs-init.o
    ld -arch arm64 -static -e _start -platform_version ios 17.0 17.0 \
        -version_load_command -no_uuid -adhoc_codesign -o apfs-init apfs-init.o
    sha256sum apfs-init
    nm apfs-init
fi
