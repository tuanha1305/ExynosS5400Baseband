#!/usr/bin/env bash
# Verify the exact native file staged by UniXNU, including the Stallion call site.
set -euo pipefail
cd /work/out/stallion/ipados-17.7.11-21H461/stallion
kernel=kernel/kernel.macho
obj=tree/build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837
native=$obj/mach.development.bcm2837.unstripped
cmp "$kernel" "$native"
python3 - "$kernel" "$native.crypto-hmac.json" <<'PY'
import hashlib, json, pathlib, sys
expected = json.loads(pathlib.Path(sys.argv[2]).read_text())["kernel_sha256"]
if hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest() != expected:
    raise SystemExit("staged image differs from the finalized source-provider kernel")
PY
export XNU_TOOLCHAIN_BIN=/opt/unixnu-linux/CommandLineTools/usr/bin
python3 -E tree/scripts/audit-xnu-kernel.py "$kernel"
python3 -E tree/scripts/audit-xnu-objects.py
llvm-nm --undefined-only "$kernel" >kernel/undefined.txt
if [[ -s kernel/undefined.txt ]]; then
    cat kernel/undefined.txt >&2
    exit 1
fi
llvm-objdump --syms "$kernel" >kernel/symbols.txt
grep -E ' O __DATA,__data _s5400_stallion_boot_result$' kernel/symbols.txt
grep -E ' F __TEXT_EXEC,__text _s5400_stallion_kernel_entry$' kernel/symbols.txt
llvm-objdump --disassemble-symbols=_arm_init --no-show-raw-insn "$kernel" >kernel/arm_init.txt
awk '
    $2 == "bl" && $4 == "<_PE_init_platform>" && !platform { platform = NR }
    $2 == "bl" && $4 == "<_s5400_stallion_kernel_entry>" { entry = NR; calls++; print }
    $2 == "bl" && $4 == "<_arm_vm_init>" && !vm { vm = NR }
    END { exit !(calls == 1 && platform && platform < entry && entry < vm) }
' kernel/arm_init.txt
echo "Verified the Stallion diagnostic call in arm_init"
