#pragma once
#include <Uefi.h>

struct interval {
    UINT64 start;
    UINT64 end; // exclusive
};
#include "stallion_ranges.inc"

static BOOLEAN plausible_display_range(UINT64 base, UINT64 bytes)
{
    if (!bytes || bytes > MAX_UINT64 - base)
        return FALSE;
    UINT64 end = base + bytes;
    for (UINTN i = 0; i < sizeof(fixed_reservations) / sizeof(*fixed_reservations); ++i)
        if (base < fixed_reservations[i].end && fixed_reservations[i].start < end)
            return FALSE;
    for (UINTN i = 0; i < sizeof(dram) / sizeof(*dram); ++i)
        if (dram[i].start <= base && end <= dram[i].end)
            return TRUE;
    return FALSE;
}

// The Mu profile expects a single reserved descriptor covering the entire GOP
// allocation. This is a consistency check, not proof of scanout or ownership.
static EFI_STATUS check_reserved(const VOID *map, UINTN size, UINTN stride, UINT64 base, UINT64 bytes)
{
    if (!bytes || bytes > MAX_UINT64 - base || !map ||
        stride < sizeof(EFI_MEMORY_DESCRIPTOR) || stride % 8 || size % stride)
        return EFI_INVALID_PARAMETER;

    BOOLEAN covered = FALSE;
    for (UINTN offset = 0; offset < size; offset += stride) {
        const EFI_MEMORY_DESCRIPTOR *desc = (const VOID *)((const UINT8 *)map + offset);
        UINT64 start = desc->PhysicalStart;
        if ((start & EFI_PAGE_MASK) || !desc->NumberOfPages ||
            desc->NumberOfPages > (MAX_UINT64 - start) / EFI_PAGE_SIZE)
            return EFI_INVALID_PARAMETER;
        UINT64 end = start + desc->NumberOfPages * EFI_PAGE_SIZE;
        if (end <= base || start >= base + bytes)
            continue;
        if (covered || desc->Type != EfiReservedMemoryType || start > base || end < base + bytes)
            return EFI_ACCESS_DENIED;
        covered = TRUE;
    }
    return covered ? EFI_SUCCESS : EFI_NOT_FOUND;
}

static EFI_STATUS inspect_map(EFI_BOOT_SERVICES *bs, UINT64 base, UINT64 bytes)
{
    UINTN size = 0, key, stride = 0;
    UINT32 version;
    EFI_MEMORY_DESCRIPTOR *map = NULL;
    EFI_STATUS status = bs->GetMemoryMap(&size, NULL, &key, &stride, &version);
    if (status != EFI_BUFFER_TOO_SMALL)
        return EFI_ERROR(status) ? status : EFI_INVALID_PARAMETER;
    // AllocatePool can itself add descriptors. Retry a bounded number of times.
    for (UINTN retry = 0; status == EFI_BUFFER_TOO_SMALL && retry < 3; ++retry) {
        if (!size || size > MAX_UINTN - EFI_PAGE_SIZE)
            return EFI_BAD_BUFFER_SIZE;
        size += EFI_PAGE_SIZE;
        status = bs->AllocatePool(EfiLoaderData, size, (VOID **)&map);
        if (EFI_ERROR(status))
            return status;
        status = bs->GetMemoryMap(&size, map, &key, &stride, &version);
        if (status == EFI_SUCCESS) {
            status = version == EFI_MEMORY_DESCRIPTOR_VERSION
                     ? check_reserved(map, size, stride, base, bytes) : EFI_UNSUPPORTED;
        }
        bs->FreePool(map);
    }
    return status;
}
