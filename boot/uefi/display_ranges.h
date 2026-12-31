#pragma once
#include <stdint.h>

// Same fixed exclusions in the ARM64 entry, the EFI review and the GOP probe.
struct interval {
    uint64_t start;
    uint64_t end; // exclusive
};
#include "stallion_ranges.inc"

// The firmware ranges supplement fixed stock DT reservations. Neither list
// identifies free RAM. Callers supply a checked, nonempty half-open range.
static inline int excluded_by_profile(uint64_t base, uint64_t end)
{
    for (unsigned i = 0; i < sizeof(fixed_reservations) / sizeof(*fixed_reservations); ++i)
        if (base < fixed_reservations[i].end && fixed_reservations[i].start < end)
            return 1;
    for (unsigned i = 0; i < sizeof(firmware_exclusions) / sizeof(*firmware_exclusions); ++i)
        if (base < firmware_exclusions[i].end && firmware_exclusions[i].start < end)
            return 1;
    return 0;
}

static inline int plausible_display_range(uint64_t base, uint64_t bytes)
{
    if (!bytes || bytes > ~(uint64_t)0 - base)
        return 0;
    uint64_t end = base + bytes;
    if (excluded_by_profile(base, end)) return 0;
    for (unsigned i = 0; i < sizeof(dram) / sizeof(*dram); ++i)
        if (dram[i].start <= base && end <= dram[i].end)
            return 1;
    return 0;
}
