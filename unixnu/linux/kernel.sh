#!/usr/bin/env bash
# The optional prelink stage reads selected IPSW members. No device tools.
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
for module in drivers/ArmDTPlatform drivers/ArmCpu drivers/SoftwareAES drivers/VirtioMmioBlock kits/XnuPrelink; do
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
profile=stallion
if [[ ${1:-} == prelink ]]; then
    profile=stallion_prelink
elif [[ ${1:-} == storage ]]; then
    profile=stallion_storage
fi
python3 upstream/unixnu defconfig "${profile}_defconfig" "${args[@]}"
case "${1:-kernel}" in
    fetch)
        python3 upstream/unixnu fetch "${args[@]}" xnu libplatform libdispatch AvailabilityVersions libpthread corecrypto-2023 IOStorageFamily
        python3 upstream/unixnu release --check --no-deps "${args[@]}" ;;
    kernel|prelink|storage)
        # Keep the upstream submodule clean. The diagnostic board has no sleep hooks.
        git -C upstream submodule update --init -- drivers/ArmCpu
        cpu=/work/out/ArmCpu-$profile
        mkdir -p "$cpu"
        git -C upstream/drivers/ArmCpu archive HEAD | tar -x -C "$cpu"
        git -C "$cpu" apply /work/port/unixnu/kernel/armcpu-diagnostic.patch
        if [[ $profile != stallion ]]; then
            git -C "$cpu" apply /work/port/unixnu/kernel/armcpu-qemu.patch
        fi
        args+=(--local-module "driver:ArmCpu=$cpu")
        if [[ $profile == stallion_storage ]]; then
            git -C upstream submodule update --init -- drivers/ArmDTPlatform
            platform=/work/out/ArmDTPlatform-$profile
            mkdir -p "$platform"
            git -C upstream/drivers/ArmDTPlatform archive HEAD | tar -x -C "$platform"
            git -C "$platform" apply /work/port/unixnu/kernel/armdt-qemu.patch
            args+=(--local-module "driver:ArmDTPlatform=$platform")
        fi
        # A failed first pass can leave startup.o.json before link.filelist exists.
        # Re-enter UniXNU's bootstrap and regenerate this one object and its record.
        obj=out/stallion/ipados-17.7.11-21H461/$profile/tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837
        startup=$obj/osfmk/DEVELOPMENT/startup.o
        if [[ -f $startup.json && ! -s $obj/link.filelist ]]; then
            rm -f "$startup" "$startup.json"
        fi
        export MAKEFLAGS=--output-sync=target
        if [[ $profile != stallion ]]; then
            inputs=/work/out/ipsw/21H461
            cache=$inputs/kernelcache.decompressed
            static=$inputs/044-76040-038.dmg.trustcache
            system=$inputs/044-76034-038.dmg.trustcache
            if [[ ! -f $cache || ! -f $static || ! -f $system ]]; then
                python3 upstream/unixnu ipsw fetch KernelCache StaticTrustCache Cryptex1,SystemTrustCache "${args[@]}"
            fi
            python3 upstream/scripts/bundle-ipsw-trust.py "$inputs/TrustCache" "$static" "$system"
            echo "7416ca4f8377146626bb284e2133c76bee6cb4e3ee0af5d648b186235a7323a7  $inputs/TrustCache" | sha256sum -c -
            python3 upstream/unixnu build kernel --kernelcache "$cache" -j "${JOBS:-8}" "${args[@]}"
            target=/work/out/stallion/ipados-17.7.11-21H461/$profile/kernel
            cp "$inputs/TrustCache" "$target/"
            python3 port/tools/prelink_inputs.py "$target"
        else
            python3 upstream/unixnu build kernel --skip-prelink -j "${JOBS:-8}" "${args[@]}"
            bash port/unixnu/linux/audit.sh
        fi ;;
    *) echo 'Expected setup, fetch, kernel, prelink or storage' >&2; exit 2 ;;
esac
