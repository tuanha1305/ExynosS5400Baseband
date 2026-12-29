#include "S5400StallionBoot.h"
#include "xnu_internal.h"
#include <pexpert/arm64/boot.h>
#include <pexpert/device_tree.h>

_Static_assert(sizeof(boot_args) == 0x480 && offsetof(boot_args, virtBase) == 8 &&
               offsetof(boot_args, topOfKernelData) == 32 &&
               offsetof(boot_args, deviceTreeP) == 96 &&
               offsetof(boot_args, deviceTreeLength) == 104 &&
               offsetof(boot_args, memSizeActual) == 1144, "unsupported boot ABI");

/* Apple device tree data can be only four-byte aligned. */
static bool values(DTEntry node, const char *key, uint64_t a, uint64_t b, unsigned count)
{
    const void *raw = NULL;
    unsigned size = 0;
    const uint64_t words[] = {a, b};
    if (SecureDTGetProperty(node, key, &raw, &size) != kSuccess || !raw || size != count * 8)
        return false;
    for (unsigned i = 0; i < size; ++i)
        if (((const uint8_t *)raw)[i] != ((const uint8_t *)words)[i])
            return false;
    return true;
}

static bool usable(uint64_t start, uint64_t bytes)
{
    static const struct { uint64_t base, size; } fixed[] = {
#include "stallion-memory.inc"
    };
    if (start < 0x80000000 || start >= 0x100000000ull || bytes < 0x10000000 ||
        bytes > 0x100000000ull - start || ((start | bytes) & 0x1fffff))
        return false;
    for (unsigned i = 0; i < sizeof fixed / sizeof fixed[0]; ++i)
        if (fixed[i].base < start + bytes && start < fixed[i].base + fixed[i].size)
            return false;
    return true;
}

enum s5400_result s5400_stallion_boot_check(const struct boot_args *args,
                                            uint64_t args_pa, uint32_t id, uint32_t rev)
{
    if (!args || args->Revision != kBootArgsRevision2 || args->Version != kBootArgsVersion2)
        return S5400_INVALID;
    const uint64_t p = args->physBase, v = args->virtBase, size = args->memSize;
    const uint64_t top = args->topOfKernelData, dt = (uintptr_t)args->deviceTreeP;
    const uint32_t length = args->deviceTreeLength;
    if (!usable(p, size) || args->memSizeActual != size || v < 0xffff000000000000ull ||
        v > UINT64_MAX - (size - 1) || (v & 0x1fffff) || top <= p || top >= p + size ||
        ((args_pa | dt | top) & 4095) || args_pa < p || args_pa >= top ||
        dt < v || dt - v >= top - p || length < 8 || length > (16u << 20))
        return S5400_INVALID;
    const uint64_t tree_pa = p + (dt - v);
    if (args_pa + sizeof *args > tree_pa || length > top - tree_pa)
        return S5400_INVALID;

    DTEntry root, chosen, map;
    if (SecureDTLookupEntry(NULL, "/", &root) != kSuccess || root != args->deviceTreeP ||
        SecureDTLookupEntry(NULL, "/chosen", &chosen) != kSuccess || !chosen ||
        SecureDTLookupEntry(NULL, "/chosen/memory-map", &map) != kSuccess || !map ||
        !values(chosen, "dram-base", p, 0, 1) ||
        !values(chosen, "dram-size", size, 0, 1) ||
        !values(chosen, "darwinboot-memory-size", size, 0, 1) ||
        !values(map, "BootArgs", args_pa, sizeof *args, 2) ||
        !values(map, "DeviceTree", tree_pa, length, 2))
        return S5400_INVALID;

    const struct s5400_board *board = s5400_board_lookup(id, rev);
    if (id != 0x61306 || !board || !s5400_stallion_platform(board))
        return S5400_BOARD_MISMATCH;
    return s5400_xnu_admit(board);
}
