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

static BOOLEAN bytes_in_ram(const struct boot_fdt *s, UINT64 start_addr, UINT64 length)
{
    if (!s || !start_addr || !length ||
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

BOOLEAN stallion_range_in_ram(const struct boot_fdt *s, UINT64 start_addr, UINT64 length)
{
    return !((start_addr | length) & EFI_PAGE_MASK) && bytes_in_ram(s, start_addr, length);
}

// The bootloader's ramdisk is external to the SEC map and may end mid-page.
// Inspect only the property values, never memory at the supplied addresses.
static EFI_STATUS initrd_range(const void *dt, const struct boot_fdt *s, struct boot_range *rd)
{
    int node, chosen = -1;
    fdt_for_each_subnode(node, dt, 0) {
        int n;
        const char *name = fdt_get_name(dt, node, &n);
        if (!name) return EFI_COMPROMISED_DATA;
        if (n < 6 || memcmp(name, "chosen", 6) || (n > 6 && name[6] != '@')) continue;
        if (n != 6 || chosen >= 0) return EFI_COMPROMISED_DATA;
        chosen = node;
    }
    if (node != -FDT_ERR_NOTFOUND) return EFI_COMPROMISED_DATA;
    if (chosen < 0) return EFI_SUCCESS;

    UINT64 bounds[2] = {0, 0};
    unsigned seen = 0;
    int offset, width = 0;
    fdt_for_each_property_offset(offset, dt, chosen) {
        const char *name;
        int n;
        const fdt32_t *value = fdt_getprop_by_offset(dt, offset, &name, &n);
        if (!value || !name) return EFI_COMPROMISED_DATA;
        unsigned i;
        if (strlen(name) == sizeof("linux,initrd-start") - 1 &&
            !memcmp(name, "linux,initrd-start", sizeof("linux,initrd-start"))) i = 0;
        else if (strlen(name) == sizeof("linux,initrd-end") - 1 &&
                 !memcmp(name, "linux,initrd-end", sizeof("linux,initrd-end"))) i = 1;
        else continue;
        if ((seen & (1U << i)) || (width && width != n) || (n != 4 && n != 8))
            return EFI_COMPROMISED_DATA;
        seen |= 1U << i;
        width = n;
        bounds[i] = fdt32_ld(value);
        if (n == 8) bounds[i] = (bounds[i] << 32) | fdt32_ld(value + 1);
    }
    if (offset != -FDT_ERR_NOTFOUND) return EFI_COMPROMISED_DATA;
    if (!seen) return EFI_SUCCESS;
    if (seen != 3 || bounds[0] >= bounds[1]) return EFI_COMPROMISED_DATA;
    rd->base = bounds[0];
    rd->size = bounds[1] - bounds[0];
    if (!bytes_in_ram(s, rd->base, rd->size) ||
        overlaps(rd->base, bounds[1], (UINTN)dt, fdt_totalsize(dt)) ||
        boot_fdt_reserved(dt, rd->base, bounds[1]))
        return EFI_ACCESS_DENIED;
    return EFI_SUCCESS;
}

EFI_STATUS stallion_prepare(UINTN address, UINT64 heap, UINT64 length, struct boot_fdt *s)
{
    const void *dt = (const void *)address;
    // These bounds must come from the platform, independently of DT contents.
    if (address < STALLION_DTB_START || address >= STALLION_DTB_END ||
        read_boot_fdt(dt, STALLION_DTB_END - address, s))
        return EFI_COMPROMISED_DATA;
    struct boot_range rd = {0, 0};
    EFI_STATUS status = initrd_range(dt, s, &rd);
    if (EFI_ERROR(status)) return status;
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
            overlaps(start, end, rd.base, rd.size) ||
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
