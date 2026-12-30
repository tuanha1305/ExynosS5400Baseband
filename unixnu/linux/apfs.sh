#!/bin/bash
# Build a fresh APFS data image. No host block devices or mounts.
set -euo pipefail
scripts=$(cd "$(dirname "$0")" && pwd)
case ${1:-} in
    ""|--files) ;;
    *) echo "Expected --files or no argument" >&2; exit 2 ;;
esac
pin=b9c4cb404f88ffab6c4f260bbab29a8fb4784907
work=$(mktemp -d /work/stallion-apfs.XXXXXXXX)
trap 'rm -rf -- "${work:?}"' EXIT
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
if [[ ${1:-} == --files ]]; then
    bash "$scripts/apfs-writer.sh"
    mv -T writer/root/stallion.bin "$out/stallion.bin"
    mv -T writer/files.img "$out/files.img"
else
    mv -T data.img "$out/data.img"
    sha256sum "$out/data.img"
fi
