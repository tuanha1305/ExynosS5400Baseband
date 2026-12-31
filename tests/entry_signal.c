// QEMU-only diagnostic. Linux always receives a virt tree. The input at
// x0 stays read-only in both the separate-tree and copy tests.
#if !defined(STALLION_VM_SIGNAL) || !defined(VM_TOKEN)
#error "Build only with tools/entry_signal.py"
#endif
#include <libfdt.h>
#include "Review.h"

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

#ifdef VM_INITRD_BYTES
extern unsigned char vm_tree[0xe0000] __attribute__((visibility("hidden")));
extern char _start[] __attribute__((visibility("hidden")));
extern char image_end[] __attribute__((visibility("hidden")));
// Only the runner owns these disjoint VM slots. No address is taken
// from a phone tree or used to discover free RAM.
static int accept_virt(const void *src)
{
    struct boot_fdt s;
    uint64_t image = (uintptr_t)_start, limit = (uintptr_t)image_end;
    if (image < 0x44000000 || limit > 0x48000000 || limit <= image ||
        (uintptr_t)src != 0x48000000 || fdt_totalsize(src) > sizeof(vm_tree) - 40 ||
        read_boot_fdt(src, fdt_totalsize(src), &s) || s.count != 1 ||
        s.memory[0].base != 0x40000000 || s.memory[0].size != 0x20000000 ||
        s.framebuffer.size || fdt_node_check_compatible(src, 0, "linux,dummy-virt"))
        return 0;
    // The loaded image includes the workspace, guard pages and private stack.
    if (boot_fdt_reserved(src, 0x40200000, 0x44000000) ||
        boot_fdt_reserved(src, image, limit) ||
        boot_fdt_reserved(src, 0x48000000, 0x48100000) ||
        boot_fdt_reserved(src, 0x4c000000, 0x4c000000 + VM_INITRD_BYTES)) return 0;
    int chosen = fdt_path_offset(src, "/chosen"), a, b;
    if (chosen < 0) return 0;
    const fdt64_t *start = fdt_getprop(src, chosen, "linux,initrd-start", &a);
    const fdt64_t *end = fdt_getprop(src, chosen, "linux,initrd-end", &b);
    if (!start || !end || a != 8 || b != 8 || fdt64_ld(start) != 0x4c000000 ||
        fdt64_ld(end) != 0x4c000000 + VM_INITRD_BYTES) return 0;
    int child;
    fdt_for_each_subnode(child, src, 0) {
        int len;
        const char *name = fdt_get_name(src, child, &len);
        if (!name || (len >= 4 && !memcmp(name, "uvm-", 4))) return 0;
    }
    return child == -FDT_ERR_NOTFOUND;
}
#endif

void *vm_signal(uint64_t el, uint64_t board, uint64_t layout, uint64_t counter, const void *input)
{
    if ((el != 4 && el != 8) || board > 255 || (layout > 31 && layout != ~0ULL))
        return NULL;
#ifdef VM_INITRD_BYTES
    // The Stallion reviewer must still reject virt as the wrong board.
    if (board != BAD_BOARD || layout != ~0ULL || !accept_virt(input)) return NULL;
    void *dt = vm_tree;
    const size_t capacity = sizeof(vm_tree);
#else
    void *dt = (void *)(uintptr_t)0x4a000000;
    const size_t capacity = 0x100000;
    if ((uintptr_t)input != 0x48000000 || fdt_check_full(dt, capacity) ||
        fdt_node_check_compatible(dt, 0, "linux,dummy-virt")) return NULL;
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
#endif
    char name[] = RECORD;
    digits(name + 17, 1, el >> 2);
    digits(name + 19, 2, board);
    digits(name + 22, 2, layout);
    digits(name + 25, 6, counter);
#ifdef VM_INITRD_BYTES
    if (fdt_open_into(input, dt, capacity) || fdt_add_subnode(dt, 0, name) < 0 ||
        fdt_pack(dt)) return NULL;
#else
    if (fdt_set_name(dt, slot, name)) return NULL;
#endif
    if (fdt_check_full(dt, capacity)) return NULL;
    return dt;
}
