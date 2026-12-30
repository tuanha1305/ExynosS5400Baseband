#pragma once
#include <stdint.h>
#include <stddef.h>

#define STALLION_FDT_HOB_GUID \
    {0x9c158861, 0x5fc1, 0x4927, {0xab, 0x6a, 0x1c, 0x48, 0x55, 0x9e, 0xe2, 0x46}}

struct boot_range {
    uint64_t base, size;
};

enum boot_reservation { BOOT_ABL, BOOT_PKVM, BOOT_SEC_DRAM, BOOT_SEC_PT, BOOT_RESERVED_COUNT };

// Diagnostic values only. No pointers into the bootloader's temporary DTB.
struct boot_fdt {
    struct boot_range memory[8];
    unsigned count;
    struct boot_range reserved[BOOT_RESERVED_COUNT]; // size zero if absent
    struct boot_range framebuffer;
    uint32_t width, height, stride;
    char format[24];
};

// After read_boot_fdt succeeds, reject overlap or unresolvable static exclusions.
int boot_fdt_reserved(const void *blob, uint64_t start, uint64_t end);
// The caller must supply an accessible window. Discard the result on error.
int read_boot_fdt(const void *blob, size_t available, struct boot_fdt *out);
