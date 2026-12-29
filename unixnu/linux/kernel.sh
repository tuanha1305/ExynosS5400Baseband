#!/usr/bin/env bash
# Run in the dedicated Linux workspace. Never fetch an IPSW or invoke device tools.
set -euo pipefail
cd /work
pin=8d507acef18c003e276199af3a72edecf27fa881
if [[ ! -d upstream/.git ]]; then
    git init -q upstream
    git -C upstream remote add origin https://github.com/UniXNU/UniXNU.git
fi
if ! git -C upstream rev-parse --verify HEAD >/dev/null 2>&1; then
    git -C upstream fetch -q --depth 1 origin "$pin"
    git -C upstream checkout -q --detach "$pin"
fi
[[ $(git -C upstream rev-parse HEAD) == "$pin" ]] || { echo 'Unexpected UniXNU checkout' >&2; exit 1; }
for module in drivers/ArmDTPlatform drivers/ArmCpu drivers/SoftwareAES kits/XnuPrelink; do
    if ! git -C upstream config --get-all submodule.active | grep -Fxq "$module"; then
        git -C upstream config --add submodule.active "$module"
    fi
done
if [[ ${1:-} == setup ]]; then
    installer=upstream/scripts/linux/setup-toolchain.py
    python3 "$installer" --check
    bash port/unixnu/linux/build-clang.sh
    exec python3 "$installer" --package-manager none -j "${JOBS:-6}"
fi
args=(-D /work/port/unixnu --out /work/out)
python3 upstream/unixnu defconfig stallion_defconfig "${args[@]}"
case "${1:-kernel}" in
    fetch)
        python3 upstream/unixnu fetch "${args[@]}" xnu libplatform libdispatch AvailabilityVersions libpthread corecrypto-2023 IOStorageFamily
        python3 upstream/unixnu release --check --no-deps "${args[@]}" ;;
    kernel)
        # Keep the upstream submodule clean. The diagnostic board has no sleep hooks.
        git -C upstream submodule update --init -- drivers/ArmCpu
        cpu=/work/out/ArmCpu-stallion
        mkdir -p "$cpu"
        git -C upstream/drivers/ArmCpu archive HEAD | tar -x -C "$cpu"
        git -C "$cpu" apply /work/port/unixnu/kernel/armcpu-diagnostic.patch
        args+=(--local-module "driver:ArmCpu=$cpu")
        # A failed first pass can leave startup.o.json before link.filelist exists.
        # Re-enter UniXNU's bootstrap and regenerate this one object and its record.
        obj=out/stallion/ipados-17.7.11-21H461/stallion/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837
        startup=$obj/osfmk/DEVELOPMENT/startup.o
        if [[ -f $startup.json && ! -s $obj/link.filelist ]]; then
            rm -f "$startup" "$startup.json"
        fi
        export MAKEFLAGS=--output-sync=target
        python3 upstream/unixnu build kernel --skip-prelink -j "${JOBS:-8}" "${args[@]}"
        bash port/unixnu/linux/audit.sh ;;
    *) echo 'Expected setup, fetch or kernel' >&2; exit 2 ;;
esac
