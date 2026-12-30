#include <libfdt.h>
#include "sec_fdt.h"
#include <Library/HobLib.h>
#include <Library/PcdLib.h>

// Private ABI v1. The HOB contains a copy, never the address of a temporary DTB.
static const EFI_GUID snapshot_guid = {
    0x9c158861, 0x5fc1, 0x4927, {0xab, 0x6a, 0x1c, 0x48, 0x55, 0x9e, 0xe2, 0x46}
};
_Static_assert(sizeof(struct boot_fdt) == 256, "change the HOB GUID when changing layout");

static BOOLEAN overlaps(UINT64 heap, UINT64 end, UINT64 start, UINT64 bytes)
{
    return bytes && (bytes > MAX_UINT64 - start || (start < end && heap < start + bytes));
}

BOOLEAN stallion_heap_in_ram(const struct boot_fdt *s, UINT64 heap, UINT64 length)
{
    if (!s || !heap || length < EFI_PAGE_SIZE || ((heap | length) & EFI_PAGE_MASK) ||
        length > MAX_UINT64 - heap || s->count > ARRAY_SIZE(s->memory))
        return FALSE;
    UINT64 end = heap + length;
    unsigned hits = 0;
    for (unsigned i = 0; i < s->count; ++i) {
        const struct boot_range *r = &s->memory[i];
        if (!r->size || r->size > MAX_UINT64 - r->base)
            return FALSE;
        if (overlaps(heap, end, r->base, r->size)) {
            if (r->base > heap || r->base + r->size < end)
                return FALSE;
            ++hits;
        }
    }
    if (hits != 1 || overlaps(heap, end, s->framebuffer.base, s->framebuffer.size))
        return FALSE;
    for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i)
        if (overlaps(heap, end, s->reserved[i].base, s->reserved[i].size))
            return FALSE;
    return TRUE;
}

EFI_STATUS stallion_prepare(UINTN address, UINT64 heap, UINT64 length, struct boot_fdt *s)
{
    const void *dt = (const void *)address;
    // These bounds must come from the platform, independently of DT contents.
    if (address < STALLION_DTB_START || address >= STALLION_DTB_END ||
        read_boot_fdt(dt, STALLION_DTB_END - address, s))
        return EFI_COMPROMISED_DATA;
    if (!stallion_heap_in_ram(s, heap, length))
        return EFI_ACCESS_DENIED;
    UINT64 end = heap + length;
    if (overlaps(heap, end, address, fdt_totalsize(dt)) ||
        overlaps(heap, end, FixedPcdGet64(PcdFdBaseAddress), FixedPcdGet32(PcdFdSize)) ||
        overlaps(heap, end, FixedPcdGet64(PcdCPUCoresStackBase), FixedPcdGet32(PcdCPUCorePrimaryStackSize)) ||
        boot_fdt_reserved(dt, heap, end))
        return EFI_ACCESS_DENIED;
    return EFI_SUCCESS;
}

EFI_STATUS stallion_publish(struct boot_fdt *s)
{
    return BuildGuidDataHob(&snapshot_guid, s, sizeof(*s)) ? EFI_SUCCESS : EFI_OUT_OF_RESOURCES;
}

const struct boot_fdt *stallion_snapshot(void)
{
    const EFI_HOB_GUID_TYPE *hob = GetFirstGuidHob(&snapshot_guid);
    if (!hob || GET_GUID_HOB_DATA_SIZE(hob) != sizeof(struct boot_fdt))
        return NULL;
    return GET_GUID_HOB_DATA(hob);
}
