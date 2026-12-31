// Allocation-free checks shared by the diskless kernel and board review.
#include <libfdt.h>
#include "Handoff.h"

int gki_header_matches(const void *kernel)
{
    if (!kernel || ((uintptr_t)kernel & (GKI_OFFSET - 1))) return 0;
    const uint64_t *words = kernel;
    return words[1] == 0 && words[2] == GKI_SPAN && words[3] == 10 &&
           !memcmp((const char *)kernel + 56, "ARM\x64", 4);
}

static uint32_t le32(const uint8_t *p)
{
    return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

int bootconfig_valid(const void *initrd, size_t bytes)
{
    if (!initrd || bytes < 25 || bytes > ~(uintptr_t)0 - (uintptr_t)initrd) return 0;
    const uint8_t *trailer = (const uint8_t *)initrd + bytes - 20;
    if (memcmp(trailer + 8, "#BOOTCONFIG\n", 12)) return 0;
    uint32_t length = le32(trailer);
    if (!length || length > bytes - 24 || length > 32768) return 0;
    const uint8_t *data = trailer - length;
    uint32_t sum = 0;
    for (uint32_t i = 0; i < length; ++i) sum += data[i];
    return sum == le32(trailer + 4);
}

int copy_marked_tree(const void *source, void *target, size_t capacity, const char *name)
{
#ifdef STALLION_RELAY
    static const char prefix[] = "uxr-";
#else
    static const char prefix[] = "uvm-";
#endif
    if (!source || !target || !name || capacity < 80 || capacity > 2U << 20 ||
        strlen(name) != 31 || memcmp(name, prefix, 4)) return 0;
    uintptr_t src = (uintptr_t)source, dst = (uintptr_t)target;
    size_t size = fdt_totalsize(source);
    if ((src | dst) & 7 || size > capacity - 40 ||
        src > ~(uintptr_t)0 - size || dst > ~(uintptr_t)0 - capacity ||
        (src < dst + capacity && dst < src + size) || fdt_check_full(source, size)) return 0;
    int child;
    fdt_for_each_subnode(child, source, 0) {
        int length;
        const char *old = fdt_get_name(source, child, &length);
        if (!old || (length >= 4 && !memcmp(old, "uvm-", 4))) return 0;
#ifdef STALLION_RELAY
        if (length >= 4 && !memcmp(old, prefix, 4)) return 0;
#endif
    }
    if (child != -FDT_ERR_NOTFOUND || fdt_open_into(source, target, capacity) ||
        fdt_add_subnode(target, 0, name) < 0 || fdt_pack(target)) return 0;
    return !fdt_check_full(target, capacity);
}
