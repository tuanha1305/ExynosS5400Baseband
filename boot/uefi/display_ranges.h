#pragma once
#include <stdint.h>

// Same fixed exclusions in the ARM64 entry, the EFI review and the GOP probe.
struct interval {
    uint64_t start;
    uint64_t end; // exclusive
};
#include "stallion_ranges.inc"

static int plausible_display_range(uint64_t base, uint64_t bytes)
{
    if (!bytes || bytes > ~(uint64_t)0 - base)
        return 0;
    uint64_t end = base + bytes;
    for (unsigned i = 0; i < sizeof(fixed_reservations) / sizeof(*fixed_reservations); ++i)
        if (base < fixed_reservations[i].end && fixed_reservations[i].start < end)
            return 0;
    for (unsigned i = 0; i < sizeof(dram) / sizeof(*dram); ++i)
        if (dram[i].start <= base && end <= dram[i].end)
            return 1;
    return 0;
}
