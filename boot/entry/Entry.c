#include <libfdt.h>
#include "Review.h"
#include "display_ranges.h"
#include "FdtSupport.h"

// These findings describe the supplied layout, never ownership or permission
// to use any range. End addresses are exclusive. No initrd bytes are read.
enum { IMAGE_CONFLICT = 1, DTB_CONFLICT = 2, INITRD_INVALID = 4, INITRD_CONFLICT = 8,
       INITRD_WINDOW = 16 };

static int conflict(const void *dt, const struct boot_fdt *s, uint64_t lo, uint64_t hi)
{
    if (lo >= hi || hi > (1ULL << 48) || excluded_by_profile(lo, hi)) return 1;
    unsigned banks = 0;
    for (unsigned i = 0; i < s->count; ++i) {
        struct boot_range r = s->memory[i];
        if (lo < r.base + r.size && r.base < hi) {
            if (lo < r.base || hi > r.base + r.size) return 1;
            ++banks;
        }
    }
    struct boot_range fb = s->framebuffer;
    return banks != 1 || (fb.size && lo < fb.base + fb.size && fb.base < hi) ||
           boot_fdt_reserved(dt, lo, hi);
}

static uint64_t address(const fdt32_t *p, int length)
{
    if (length == 4) return fdt32_ld(p);
    return ((uint64_t)fdt32_ld(p) << 32) | fdt32_ld(p + 1);
}

static unsigned placement(const void *dt, const struct boot_fdt *s, uint64_t image, uint64_t end)
{
    uint64_t tree = (uintptr_t)dt, limit = tree + fdt_totalsize(dt);
    unsigned flags = conflict(dt, s, image, end) ? IMAGE_CONFLICT : 0;
    if (conflict(dt, s, tree, limit)) flags |= DTB_CONFLICT;
    int chosen = fdt_path_offset(dt, "/chosen");
    if (chosen == -FDT_ERR_NOTFOUND) return flags;
    if (chosen < 0) return flags | INITRD_INVALID;
    int a, b;
    const fdt32_t *start = fdt_getprop(dt, chosen, "linux,initrd-start", &a);
    const fdt32_t *stop = fdt_getprop(dt, chosen, "linux,initrd-end", &b);
    if (a == -FDT_ERR_NOTFOUND && b == -FDT_ERR_NOTFOUND) return flags;
    if (!start || !stop || a != b || (a != 4 && a != 8)) return flags | INITRD_INVALID;
    uint64_t lo = address(start, a), hi = address(stop, b);
    if (lo >= hi) return flags | INITRD_INVALID;
    if (conflict(dt, s, lo, hi) || (lo < end && image < hi) || (lo < limit && tree < hi))
        flags |= INITRD_CONFLICT;
    // ARM64 Linux requires a shared 1 GiB aligned window of at most 32 GiB.
    uint64_t base = (lo < image ? lo : image) & ~((1ULL << 30) - 1);
    if ((hi > end ? hi : end) - base > (32ULL << 30)) flags |= INITRD_WINDOW;
    return flags;
}

// Two 64-bit words are returned in x0 and x1 under AAPCS64.
struct findings { uint64_t board, layout; };

struct findings inspect_tree(const void *dt, size_t size, uint64_t image, uint64_t end)
{
    struct boot_fdt snapshot;
    unsigned issues = review_stallion(dt, size, &snapshot);
    uint64_t layout = (issues & (BAD_DTB | BAD_BOARD)) ? ~(uint64_t)0 :
                      placement(dt, &snapshot, image, end);
    return (struct findings){issues, layout};
}

#ifdef STALLION_RELAY
#include "Handoff.h"
extern char vm_tree[RELAY_CAPACITY] __attribute__((visibility("hidden")));
struct relay_result { void *tree; uint64_t order; };

// Record relative ordering only. Absolute input pointers stay in registers.
// The initrd is described by /chosen and is never dereferenced here.
struct relay_result relay_measure(const void *dt, uint64_t el, uint64_t board,
                                  uint64_t layout, uint64_t base)
{
    const struct relay_result stop = {0};
#ifdef STALLION_VIRT_PREFLIGHT
    // This build must pass the exact dummy-virt compatibility check below.
    if (board != BAD_BOARD) return stop;
#endif
    if (board == BAD_BOARD) {
        static const char virt[] = "linux,dummy-virt";
        struct boot_fdt s;
        int n;
        const char *value = fdt_getprop(dt, 0, "compatible", &n);
        if (!value || n != sizeof(virt) || memcmp(value, virt, n) ||
            read_boot_fdt(dt, fdt_totalsize(dt), &s) || s.count != 1 ||
            placement(dt, &s, base, base + GKI_OFFSET + GKI_SPAN)) return stop;
    } else if ((board != 0 && board != NO_SCANOUT) || layout) return stop;
    int chosen = fdt_path_offset(dt, "/chosen"), n;
    if (chosen < 0) return stop;
    const fdt32_t *start = fdt_getprop(dt, chosen, "linux,initrd-start", &n);
    if (!start || (n != 4 && n != 8) || !gki_header_matches((void *)(base + GKI_OFFSET)))
        return stop;
    uint64_t disk = address(start, n), tree = (uintptr_t)dt;
    unsigned order = (tree > base) | ((disk > base) << 1) | ((disk > tree) << 2);
    static const char hex[] = "0123456789abcdef";
    char name[] = "uxr-" RELAY_TOKEN "-0-00-00-000000";
    name[17] = '0' + el / 4;
    name[19] = hex[board >> 4];
    name[20] = hex[board & 15];
    name[22] = hex[(layout >> 4) & 15];
    name[23] = hex[layout & 15];
    name[30] = hex[order];
    if (!copy_marked_tree(dt, vm_tree, sizeof(vm_tree), name)) return stop;
    return (struct relay_result){vm_tree, order};
}
#endif
