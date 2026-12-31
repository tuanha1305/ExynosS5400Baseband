// QEMU-only diagnostic. Linux always receives a virt tree. The input at
// x0 stays read-only in both the separate-tree and copy tests.
#if !defined(STALLION_VM_SIGNAL) || !defined(VM_TOKEN)
#error "Build only with tools/entry_signal.py"
#endif
#include <libfdt.h>
#include "Review.h"
#include "Handoff.h"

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
#ifdef STALLION_VM_REVIEW
// Only the low slice of the synthetic Stallion map is backed by QEMU.
#define VM_LIMIT 0x90000000
#else
#define VM_LIMIT 0x60000000
#endif
struct extent { uint64_t lo, hi; };

static int disjoint(const void *src, const struct extent *ranges, unsigned count)
{
    for (unsigned i = 0; i < count; ++i) {
        struct extent r = ranges[i];
        if (r.lo < 0x40000000 || r.hi > VM_LIMIT || r.lo >= r.hi ||
            boot_fdt_reserved(src, r.lo, r.hi)) return 0;
        for (unsigned j = 0; j < i; ++j)
            if (ranges[j].lo < r.hi && r.lo < ranges[j].hi) return 0;
    }
    return 1;
}

static int accept_inputs(const void *src, uint64_t kernel)
{
    uint64_t image = (uintptr_t)_start, limit = (uintptr_t)image_end;
    if (image < 0x40000000 || image >= VM_LIMIT || kernel != image + GKI_OFFSET ||
        fdt_totalsize(src) > sizeof(vm_tree) - 40) return 0;
#ifndef STALLION_VM_REVIEW
    struct boot_fdt s;
    if (read_boot_fdt(src, fdt_totalsize(src), &s) || s.count != 1 ||
        s.memory[0].base != 0x40000000 || s.memory[0].size != 0x20000000 ||
        s.framebuffer.size || fdt_node_check_compatible(src, 0, "linux,dummy-virt"))
        return 0;
#endif
#ifdef STALLION_VM_CONTIGUOUS
    if (limit > kernel) return 0;
    limit = kernel; // The alignment gap travels with the image.
#endif
    int chosen = fdt_path_offset(src, "/chosen"), a, b;
    if (chosen < 0) return 0;
    const fdt64_t *start = fdt_getprop(src, chosen, "linux,initrd-start", &a);
    const fdt64_t *end = fdt_getprop(src, chosen, "linux,initrd-end", &b);
    if (!start || !end || a != 8 || b != 8) return 0;
    uint64_t lo = fdt64_ld(start), hi = fdt64_ld(end);
    if ((lo & 4095) || hi <= lo || hi - lo != VM_INITRD_BYTES || hi - lo < 20) return 0;
    // image_size covers the kernel's zero-fill tail, beyond the file bytes.
    const struct extent ranges[] = {
        {image, limit}, {kernel, kernel + GKI_SPAN},
        {(uintptr_t)src, (uintptr_t)src + fdt_totalsize(src)}, {lo, hi}
    };
    if (!disjoint(src, ranges, sizeof(ranges) / sizeof(ranges[0]))) return 0;
    if (!gki_header_matches((const void *)(uintptr_t)kernel) ||
        !bootconfig_valid((const void *)(uintptr_t)lo, hi - lo)) return 0;
#ifdef VM_LZ4
    if (memcmp((const void *)(uintptr_t)lo, "\x02\x21\x4c\x18", 4)) return 0;
#else
    if (memcmp((const void *)(uintptr_t)lo, "070701", 6)) return 0;
#endif
    return 1;
}
#endif

void *vm_signal(uint64_t el, uint64_t board, uint64_t layout, uint64_t counter,
                const void *input, uint64_t kernel)
{
    if ((el != 4 && el != 8) || board > 255 || (layout > 31 && layout != ~0ULL))
        return NULL;
#ifdef VM_INITRD_BYTES
#ifdef STALLION_VM_REVIEW
    // inspect_tree reviewed the whole contiguous fixture, including GKI.
    if (board || layout) return NULL;
#else
    // The Stallion reviewer must still reject virt as the wrong board.
    if (board != BAD_BOARD || layout != ~0ULL) return NULL;
#endif
    if (!accept_inputs(input, kernel)) return NULL;
    void *dt = vm_tree;
    const size_t capacity = sizeof(vm_tree);
#else
    void *dt = (void *)(uintptr_t)0x4a000000;
    const size_t capacity = 0x100000;
    if (kernel != 0x40200000 || (uintptr_t)input != 0x48000000 || fdt_check_full(dt, capacity) ||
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
    if (!copy_marked_tree(input, dt, capacity, name)) return NULL;
#else
    if (fdt_set_name(dt, slot, name)) return NULL;
#endif
    if (fdt_check_full(dt, capacity)) return NULL;
    return dt;
}
