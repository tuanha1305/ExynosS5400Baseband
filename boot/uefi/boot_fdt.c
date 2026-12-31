#include <libfdt.h>
#include "boot_fdt.h"

static int exact(const void *dt, int node, const char *key, const char *value)
{
    int n;
    const char *p = fdt_getprop(dt, node, key, &n);
    return p && n == (int)strlen(value) + 1 && !memcmp(p, value, n);
}

static int active(const void *dt, int node)
{
    return !fdt_getprop(dt, node, "status", NULL) || exact(dt, node, "status", "okay") ||
           exact(dt, node, "status", "ok");
}

static uint32_t word(const void *dt, int node, const char *name)
{
    int len;
    const fdt32_t *p = fdt_getprop(dt, node, name, &len);
    return p && len == 4 ? fdt32_ld(p) : 0;
}

static uint64_t cells(const fdt32_t *p, unsigned n)
{
    return n == 2 ? ((uint64_t)fdt32_ld(p) << 32) | fdt32_ld(p + 1) : fdt32_ld(p);
}

// Stallion uses two address cells and one size cell. QEMU can use two of each.
static int ranges(const void *dt, int parent, int node, struct boot_range *dest, unsigned room)
{
    unsigned a = word(dt, parent, "#address-cells"), s = word(dt, parent, "#size-cells");
    int len;
    const fdt32_t *p = fdt_getprop(dt, node, "reg", &len);
    if (!p || len <= 0 || a != 2 || (s != 1 && s != 2) || len % (4 * (a + s)))
        return -1;
    unsigned count = len / (4 * (a + s));
    if (count > room)
        return -1;
    for (unsigned i = 0; i < count; ++i, p += a + s) {
        uint64_t base = cells(p, a), size = cells(p + a, s);
        if (!size || size > ~(uint64_t)0 - base)
            return -1;
        dest[i].base = base;
        dest[i].size = size;
    }
    return (int)count;
}

static int read_reserved(const void *dt, struct boot_fdt *out)
{
    static const char names[][24] = {"abl", "pkvm_guest_firmware", "sec_dram", "sec_pt"};
    int parent = fdt_path_offset(dt, "/reserved-memory");
    if (parent == -FDT_ERR_NOTFOUND)
        return 0;
    int len;
    if (parent < 0 || !fdt_getprop(dt, parent, "ranges", &len) || len)
        return -1;
    int node;
    fdt_for_each_subnode(node, dt, parent) {
        if (!active(dt, node))
            continue;
        const char *name = fdt_get_name(dt, node, &len);
        if (!name)
            return -1;
        for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i) {
            int n = (int)strlen(names[i]);
            if (len < n || memcmp(name, names[i], n) || (len != n && name[n] != '@'))
                continue;
            int flag;
            if (out->reserved[i].size || !fdt_getprop(dt, node, "no-map", &flag) || flag ||
                ranges(dt, parent, node, &out->reserved[i], 1) != 1)
                return -1;
        }
    }
    return node == -FDT_ERR_NOTFOUND ? 0 : -1;
}

static int reserved_except(const void *dt, uint64_t start, uint64_t end, int owner)
{
    int count = fdt_num_mem_rsv(dt);
    if (count < 0 || start >= end)
        return 1;
    for (int i = 0; i < count; ++i) {
        uint64_t a, n;
        if (fdt_get_mem_rsv(dt, i, &a, &n) || n > ~(uint64_t)0 - a ||
            (a < end && start < a + n))
            return 1;
    }
    int parent = fdt_path_offset(dt, "/reserved-memory");
    if (parent < 0)
        return parent != -FDT_ERR_NOTFOUND;
    int node;
    fdt_for_each_subnode(node, dt, parent) {
        if (node == owner) continue;
        // Preserve fixed exclusions even on disabled nodes, as in stallion.py.
        // A pool with only a size has no fixed address in this tree.
        if (!fdt_getprop(dt, node, "reg", NULL) && fdt_getprop(dt, node, "size", NULL))
            continue;
        struct boot_range r[8];
        int n = ranges(dt, parent, node, r, sizeof(r) / sizeof(r[0]));
        if (n < 1)
            return 1;
        for (int i = 0; i < n; ++i)
            if (r[i].base < end && start < r[i].base + r[i].size)
                return 1;
    }
    return node != -FDT_ERR_NOTFOUND;
}

int boot_fdt_reserved(const void *dt, uint64_t start, uint64_t end)
{
    return reserved_except(dt, start, end, -1);
}

// A simple-framebuffer memory-region takes precedence over reg. Require an
// unambiguous fixed child of /reserved-memory. Never fall back on a bad link.
static int display_range(const void *dt, int parent, int node, struct boot_fdt *out)
{
    int owner = -1;
    struct boot_range *fb = &out->framebuffer;
    if (fdt_getprop(dt, node, "memory-region", NULL)) {
        uint32_t handle = word(dt, node, "memory-region");
        if (!handle || handle == ~0U) return -1;
        int p = -1;
        while ((p = fdt_next_node(dt, p, NULL)) >= 0) {
            if (word(dt, p, "phandle") != handle && word(dt, p, "linux,phandle") != handle)
                continue;
            if (owner >= 0 || fdt_get_phandle(dt, p) != handle ||
                (fdt_getprop(dt, p, "phandle", NULL) && word(dt, p, "phandle") != handle) ||
                (fdt_getprop(dt, p, "linux,phandle", NULL) && word(dt, p, "linux,phandle") != handle))
                return -1;
            owner = p;
        }
        int rmem = fdt_path_offset(dt, "/reserved-memory");
        if (p != -FDT_ERR_NOTFOUND || owner < 0 || rmem < 0 || !active(dt, rmem) ||
            fdt_parent_offset(dt, owner) != rmem || !active(dt, owner) ||
            fdt_getprop(dt, owner, "reusable", NULL) ||
            ranges(dt, rmem, owner, fb, 1) != 1)
            return -1;
        // The review deliberately rejects contradictory duplicate descriptions.
        if (fdt_getprop(dt, node, "reg", NULL)) {
            struct boot_range other;
            if (ranges(dt, parent, node, &other, 1) != 1 ||
                other.base != fb->base || other.size != fb->size)
                return -1;
        }
        for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i)
            if (out->reserved[i].size && out->reserved[i].base == fb->base) return -1;
    } else if (ranges(dt, parent, node, fb, 1) != 1) {
        return -1;
    }
    return reserved_except(dt, fb->base, fb->base + fb->size, owner) ? -1 : 0;
}

static int read_display(const void *dt, struct boot_fdt *out)
{
    int chosen = fdt_path_offset(dt, "/chosen");
    if (chosen == -FDT_ERR_NOTFOUND)
        return 0;
    if (chosen < 0)
        return -1;
    int node;
    fdt_for_each_subnode(node, dt, chosen) {
        if (!active(dt, node) || fdt_node_check_compatible(dt, node, "simple-framebuffer"))
            continue;
        int len;
        if (fdt_getprop(dt, chosen, "ranges", &len) && len)
            return -1;
        int parent = (fdt_getprop(dt, chosen, "#address-cells", NULL) ||
                      fdt_getprop(dt, chosen, "#size-cells", NULL)) ? chosen : 0;
        if (out->framebuffer.size || display_range(dt, parent, node, out))
            return -1;
        out->width = word(dt, node, "width");
        out->height = word(dt, node, "height");
        out->stride = word(dt, node, "stride");
        int n;
        const char *fmt = fdt_getprop(dt, node, "format", &n);
        if (!fmt || n < 2 || n > (int)sizeof(out->format) || fmt[n - 1] ||
            !out->width || !out->height || out->stride < out->width ||
            (uint64_t)out->stride * out->height > out->framebuffer.size)
            return -1;
        // For the 32-bit Mu candidate the pitch must hold a complete row.
        if ((exact(dt, node, "format", "x8r8g8b8") || exact(dt, node, "format", "a8r8g8b8")) &&
            out->width > out->stride / 4)
            return -1;
        for (int i = 0; i < n - 1; ++i) {
            if (fmt[i] < '!' || fmt[i] > '~')
                return -1;
            out->format[i] = fmt[i];
        }
        out->format[n - 1] = 0;
    }
    return node == -FDT_ERR_NOTFOUND ? 0 : -1;
}

int read_boot_fdt(const void *dt, size_t available, struct boot_fdt *out)
{
    if (!dt || !out || ((uintptr_t)dt & 7) || available < sizeof(struct fdt_header) ||
        fdt_totalsize(dt) > (2U << 20) || fdt_check_full(dt, available))
        return -1;
    for (size_t i = 0; i < sizeof(*out); ++i)
        ((unsigned char *)out)[i] = 0;
    int node;
    fdt_for_each_subnode(node, dt, 0) {
        if (!active(dt, node) || !exact(dt, node, "device_type", "memory"))
            continue;
        int n = ranges(dt, 0, node, &out->memory[out->count],
                       sizeof(out->memory) / sizeof(out->memory[0]) - out->count);
        if (n < 1)
            return -1;
        out->count += n;
    }
    if (node != -FDT_ERR_NOTFOUND || !out->count || read_reserved(dt, out))
        return -1;
    return read_display(dt, out);
}
