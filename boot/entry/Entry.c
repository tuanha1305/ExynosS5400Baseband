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
