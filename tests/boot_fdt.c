// Exercise the pinned MP tree before a virtual machine can rewrite its RAM.
#include <assert.h>
#include <stdio.h>
#include <libfdt.h>
#include "boot_fdt.h"

static _Alignas(8) unsigned char blob[2U << 20];

int main(void)
{
    struct boot_fdt result;
    size_t n = fread(blob, 1, sizeof(blob), stdin);
    assert(n && feof(stdin) && !ferror(stdin));
    assert(read_boot_fdt(blob, n, &result) == 0);
    assert(fdt_node_check_compatible(blob, 0, "google,ZUMA PRO STALLION") == 0);
    assert(result.count == 1 && result.memory[0].base == 0x80000000 &&
           result.memory[0].size == 0x80000000 && !result.framebuffer.size);
    for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i)
        assert(!result.reserved[i].size);
    assert(boot_fdt_reserved(blob, 0xea400000, 0xea401000)); // CP
    assert(boot_fdt_reserved(blob, 0xf6200000, 0xf6201000)); // CP MSI
    assert(!boot_fdt_reserved(blob, 0x80000000, 0x80001000));
    assert(read_boot_fdt(blob, fdt_totalsize(blob) - 1, &result) < 0);
    assert(read_boot_fdt(blob + 1, n - 1, &result) < 0);
    puts("Pinned Stallion MP: one low bank, no bootloader display metadata");

    // Synthetic extension in memory only. The ADB observations expose names,
    // not the binary reg values.
    assert(fdt_open_into(blob, blob, sizeof(blob)) == 0);
    for (unsigned i = 0; i < 3; ++i) {
        char name[40];
        uint64_t base = 0x880000000ULL + i * 0x80000000ULL;
        snprintf(name, sizeof(name), "memory@%llx", (unsigned long long)base);
        int offset = fdt_add_subnode(blob, 0, name);
        assert(offset >= 0);
        fdt32_t reg[] = {cpu_to_fdt32(base >> 32), cpu_to_fdt32((uint32_t)base),
                         cpu_to_fdt32(0x80000000)};
        assert(fdt_setprop_string(blob, offset, "device_type", "memory") == 0);
        assert(fdt_setprop(blob, offset, "reg", reg, sizeof(reg)) == 0);
    }
    assert(read_boot_fdt(blob, sizeof(blob), &result) == 0 && result.count == 4);
    unsigned seen = 0;
    const uint64_t banks[] = {0x80000000, 0x880000000ULL, 0x900000000ULL, 0x980000000ULL};
    for (unsigned i = 0; i < result.count; ++i) {
        assert(result.memory[i].size == 0x80000000);
        for (unsigned j = 0; j < 4; ++j)
            if (result.memory[i].base == banks[j]) seen |= 1U << j;
    }
    assert(seen == 15);
    puts("Synthetic extension: all four bank addresses preserved");
    return 0;
}
