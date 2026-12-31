#include <libfdt.h>
#include "sec_fdt.h"
#include <Library/HobLib.h>
#include <Library/PcdLib.h>
#include <Library/MemoryMapLib.h>
#ifdef STALLION_QEMU_XNU
#include "Virt.h"
#endif

// Private ABI v1. The HOB contains a copy, never the address of a temporary DTB.
static const EFI_GUID snapshot_guid = STALLION_FDT_HOB_GUID;
_Static_assert(sizeof(struct boot_fdt) == 256, "change the HOB GUID when changing layout");

static BOOLEAN overlaps(UINT64 start_addr, UINT64 end, UINT64 start, UINT64 bytes)
{
    return bytes && (bytes > MAX_UINT64 - start || (start < end && start_addr < start + bytes));
}

BOOLEAN stallion_range_in_ram(const struct boot_fdt *s, UINT64 start_addr, UINT64 length)
{
    if (!s || !start_addr || length < EFI_PAGE_SIZE || ((start_addr | length) & EFI_PAGE_MASK) ||
        length > MAX_UINT64 - start_addr || s->count > ARRAY_SIZE(s->memory))
        return FALSE;
    UINT64 end = start_addr + length;
    unsigned hits = 0;
    for (unsigned i = 0; i < s->count; ++i) {
        const struct boot_range *r = &s->memory[i];
        if (!r->size || r->size > MAX_UINT64 - r->base)
            return FALSE;
        if (overlaps(start_addr, end, r->base, r->size)) {
            if (r->base > start_addr || r->base + r->size < end)
                return FALSE;
            ++hits;
        }
    }
    if (hits != 1 || overlaps(start_addr, end, s->framebuffer.base, s->framebuffer.size))
        return FALSE;
    for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i)
        if (overlaps(start_addr, end, s->reserved[i].base, s->reserved[i].size))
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
    EFI_MEMORY_REGION_DESCRIPTOR *map;
    UINT8 count;
    GetMemoryMap(&map, &count);
    if (heap != FixedPcdGet64(PcdStallionHeapBase) || length != FixedPcdGet32(PcdStallionHeapSize))
        return EFI_ACCESS_DENIED;
    for (UINT8 i = 0; i < count; ++i) {
        UINT64 start = map[i].Address, bytes = map[i].Length;
        if (!bytes || bytes > MAX_UINT64 - start)
            return EFI_ACCESS_DENIED;
        UINT64 end = start + bytes;
        if (map[i].ResourceType == MMAP_IO) {
            for (unsigned j = 0; j < s->count; ++j)
                if (overlaps(start, end, s->memory[j].base, s->memory[j].size))
                    return EFI_ACCESS_DENIED;
            continue;
        }
        BOOLEAN expected = map[i].ResourceType == SYS_MEM;
#ifdef STALLION_QEMU_XNU
        if (start == VIRT_FB)
            expected = bytes == VIRT_FB_LENGTH && map[i].ResourceType == MEM_RES &&
                       map[i].MemoryType == EfiReservedMemoryType;
#endif
        if (!expected || !stallion_range_in_ram(s, start, bytes) ||
            overlaps(start, end, address, fdt_totalsize(dt)) || boot_fdt_reserved(dt, start, end))
            return EFI_ACCESS_DENIED;
    }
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
