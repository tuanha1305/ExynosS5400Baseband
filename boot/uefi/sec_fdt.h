#pragma once
#include <PiPei.h>
#include "boot_fdt.h"

// Called before HobConstructor writes its first bytes to the DXE heap.
EFI_STATUS stallion_prepare(UINTN address, UINT64 heap, UINT64 length, struct boot_fdt *snapshot);
EFI_STATUS stallion_publish(struct boot_fdt *snapshot);
const struct boot_fdt *stallion_snapshot(void);
BOOLEAN stallion_range_in_ram(const struct boot_fdt *snapshot, UINT64 start_addr, UINT64 length);
