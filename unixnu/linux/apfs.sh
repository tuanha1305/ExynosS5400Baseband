#!/bin/bash
# Build a fresh, empty APFS data image. No host block devices or mounts.
set -euo pipefail
pin=b9c4cb404f88ffab6c4f260bbab29a8fb4784907
work=$(mktemp -d /work/stallion-apfs.XXXXXXXX)
cd "$work"
git init -q
git fetch -q --depth 1 https://github.com/linux-apfs/apfsprogs.git "$pin"
git checkout -q --detach "$pin"
test "$(git rev-parse HEAD)" = "$pin"
make -C mkapfs
make -C apfsck
truncate -s 128M data.img
./mkapfs/mkapfs -L Stallion data.img
./apfsck/apfsck data.img
out=/work/port/build/guest-init
mkdir -p "$out"
mv -T data.img "$out/data.img"
sha256sum "$out/data.img"
