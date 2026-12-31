// QEMU-only diagnostic. The input MP tree remains read-only. Linux receives
// its own virt tree, with one same-length, empty child renamed in place.
#if !defined(STALLION_VM_SIGNAL) || !defined(VM_TOKEN)
#error "Build only with tools/entry_signal.py"
#endif
#include <libfdt.h>

#define PLACEHOLDER "uvm-000000000000-0-00-00-000000"
#define RECORD "uvm-" VM_TOKEN "-0-00-00-000000"
_Static_assert(sizeof(RECORD) == sizeof(PLACEHOLDER) && sizeof(RECORD) == 32, "bad node length");

static void digits(char *out, unsigned length, uint64_t value)
{
    while (length) {
        out[--length] = "0123456789abcdef"[value & 15];
        value >>= 4;
    }
}

void *vm_signal(uint64_t el, uint64_t board, uint64_t layout, uint64_t counter)
{
    void *dt = (void *)(uintptr_t)0x4a000000;
    if ((el != 4 && el != 8) || board > 255 || (layout > 31 && layout != ~0ULL) ||
        fdt_check_full(dt, 0x100000) || fdt_node_check_compatible(dt, 0, "linux,dummy-virt"))
        return NULL;
    int slot = -1, child;
    fdt_for_each_subnode(child, dt, 0) {
        int n;
        const char *name = fdt_get_name(dt, child, &n);
        if (!name) return NULL;
        if (n < 4 || memcmp(name, "uvm-", 4)) continue;
        if (slot >= 0 || n != sizeof(PLACEHOLDER) - 1 ||
            memcmp(name, PLACEHOLDER, sizeof(PLACEHOLDER)) ||
            fdt_first_subnode(dt, child) != -FDT_ERR_NOTFOUND ||
            fdt_first_property_offset(dt, child) != -FDT_ERR_NOTFOUND)
            return NULL;
        slot = child;
    }
    if (child != -FDT_ERR_NOTFOUND || slot < 0) return NULL;
    char name[] = RECORD;
    digits(name + 17, 1, el >> 2);
    digits(name + 19, 2, board);
    digits(name + 22, 2, layout);
    digits(name + 25, 6, counter);
    if (fdt_set_name(dt, slot, name) || fdt_check_full(dt, 0x100000)) return NULL;
    return dt;
}
