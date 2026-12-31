// Compare metadata only. Register values are never used as pointers.
#include <libfdt.h>
#include "Review.h"
#include "display_ranges.h"

static int match(const void *dt, int node, const char *property, const uint32_t *expected, int count)
{
    int length;
    if (node < 0) return 0;
    const fdt32_t *p = fdt_getprop(dt, node, property, &length);
    if (!p || length != count * 4) return 0;
    for (int i = 0; i < count; ++i)
        if (fdt32_to_cpu(p[i]) != expected[i]) return 0;
    return 1;
}

static int string_is(const void *dt, int node, const char *name, const char *expected)
{
    int len;
    if (node < 0) return 0;
    const char *value = fdt_getprop(dt, node, name, &len);
    return value && len == (int)strlen(expected) + 1 && !memcmp(value, expected, len);
}

static int inside(const struct boot_fdt *s, struct boot_range r)
{
    for (unsigned i = 0; i < s->count; ++i)
        if (r.base >= s->memory[i].base && r.base + r.size <= s->memory[i].base + s->memory[i].size)
            return 1;
    return 0;
}

static int overlap(struct boot_range a, struct boot_range b)
{
    return a.size && b.size && a.base < b.base + b.size && b.base < a.base + a.size;
}

static int available_node(const void *dt, int node)
{
    return node >= 0 && (!fdt_getprop(dt, node, "status", NULL) ||
                         string_is(dt, node, "status", "okay") || string_is(dt, node, "status", "ok"));
}

// A matching first lookup can hide a second node claiming the same handle.
// Reject ambiguous targets and contradictory legacy phandles.
static int display_target(const void *dt, int node, const char *key, int target, int cells)
{
    uint32_t handle = fdt_get_phandle(dt, target);
#ifdef STALLION_CP4A
    // The PHY specifier must be zero. A null key asks only for uniqueness
    // when the caller checks a full vector (te-gpio or iommus) separately.
    if (!handle || handle == ~0U || (!key && cells)) return 0;
    if (key && ((cells != 1 && cells != 2) ||
                !match(dt, node, key, (uint32_t[]){handle, 0}, cells))) return 0;
#else
    if (!handle || handle == ~0U || !match(dt, node, key, &handle, cells)) return 0;
#endif
    int p = -1;
    while ((p = fdt_next_node(dt, p, NULL)) >= 0) {
        if (p == target) {
            if ((fdt_getprop(dt, p, "phandle", NULL) && !match(dt, p, "phandle", &handle, 1)) ||
                (fdt_getprop(dt, p, "linux,phandle", NULL) && !match(dt, p, "linux,phandle", &handle, 1)))
                return 0;
        } else if (match(dt, p, "phandle", &handle, 1) || match(dt, p, "linux,phandle", &handle, 1)) {
            return 0;
        }
    }
    return p == -FDT_ERR_NOTFOUND;
}

#ifdef STALLION_CP4A
// DT references only. Do not read a pin, change the trigger or query an IOMMU.
static int sync_links(const void *dt, int dsi)
{
    int on = fdt_path_offset(dt, "/pinctrl@10840000/disp-te-pri-on");
    int off = fdt_path_offset(dt, "/pinctrl@10840000/disp-te-pri-off");
    int len;
    static const char states[] = "hw_te_on\0hw_te_off";
    const char *names = fdt_getprop(dt, dsi, "pinctrl-names", &len);
    if (!names || len != sizeof(states) || memcmp(names, states, sizeof(states)) ||
        !available_node(dt, on) || !available_node(dt, off) ||
        !available_node(dt, fdt_parent_offset(dt, on)) ||
        !match(dt, dsi, "te_from", (uint32_t[]){0}, 1) ||
        !display_target(dt, dsi, "pinctrl-0", on, 1) ||
        !display_target(dt, dsi, "pinctrl-1", off, 1)) return 0;
    const fdt32_t *te = fdt_getprop(dt, dsi, "te-gpio", &len);
    if (!te || len != 12) return 0;
    uint32_t bank = fdt32_ld(te);
    int gpio = fdt_path_offset(dt, "/pinctrl@10840000/gpp0");
    return available_node(dt, gpio) && bank && bank != ~0U && fdt_get_phandle(dt, gpio) == bank &&
           display_target(dt, dsi, NULL, gpio, 0) && match(dt, gpio, "#gpio-cells", (uint32_t[]){2}, 1) &&
           fdt_getprop(dt, gpio, "gpio-controller", &len) && !len;
}

static int display_domain(const void *dt, int decon)
{
    int group = fdt_path_offset(dt, "/iommu_group_dpu");
    int units[] = {fdt_path_offset(dt, "/sysmmu@19840000"), fdt_path_offset(dt, "/sysmmu@19C40000")};
    uint32_t refs[2];
    for (unsigned i = 0; i < 2; ++i) {
        int unit = units[i];
        if (!available_node(dt, unit) || !string_is(dt, unit, "compatible", "samsung,sysmmu-v9") ||
            !match(dt, unit, "#iommu-cells", (uint32_t[]){0}, 1)) return 0;
        refs[i] = fdt_get_phandle(dt, unit);
        if (!refs[i] || refs[i] == ~0U || !display_target(dt, decon, NULL, unit, 0)) return 0;
    }
    return available_node(dt, group) && string_is(dt, group, "compatible", "samsung,sysmmu-group") &&
           display_target(dt, decon, "samsung,iommu-group", group, 1) &&
           match(dt, decon, "iommus", refs, 2);
}

// A valid mapping may require translation we cannot validate at entry.
// Keep such a buffer unavailable even when its numeric range looks plausible.
static int mapping_unknown(const void *dt, int node)
{
    return node < 0 || fdt_getprop(dt, node, "iommu-addresses", NULL) ||
           fdt_getprop(dt, node, "iommus", NULL) || fdt_getprop(dt, node, "iommu-map", NULL) ||
           fdt_getprop(dt, node, "dma-ranges", NULL);
}

// The connector can describe several panels. Require the primary host's
// two-way endpoint link and its own PHY before considering a framebuffer.
static int primary_route(const void *dt)
{
    int dsi = fdt_path_offset(dt, "/drmdsim@19440000");
    int phy = fdt_path_offset(dt, "/dphy_m4s4_dsim0@19460000");
    int connector = fdt_path_offset(dt, "/gs-drm-connector");
    int src = fdt_path_offset(dt, "/drmdsim@19440000/ports/port@0/endpoint");
    int dst = fdt_path_offset(dt, "/gs-drm-connector/port/endpoint");
    if (!available_node(dt, dsi) || !available_node(dt, phy) || !available_node(dt, connector) ||
        !available_node(dt, src) || !available_node(dt, dst)) return 0;
    int port = fdt_parent_offset(dt, src);
    return available_node(dt, port) && available_node(dt, fdt_parent_offset(dt, port)) &&
           available_node(dt, fdt_parent_offset(dt, dst)) &&
           match(dt, port, "reg", (uint32_t[]){0}, 1) &&
           string_is(dt, dsi, "compatible", "samsung,exynos-dsim") &&
           match(dt, dsi, "dsim,id", (uint32_t[]){0}, 1) &&
           string_is(dt, connector, "compatible", "google,drm_connector") &&
           string_is(dt, phy, "compatible", "samsung,mipi-phy-m4m4") &&
           match(dt, phy, "#phy-cells", (uint32_t[]){1}, 1) &&
           display_target(dt, dsi, "phys", phy, 2) &&
           display_target(dt, src, "remote-endpoint", dst, 1) &&
           display_target(dt, dst, "remote-endpoint", src, 1) && sync_links(dt, dsi);
}
#endif

// read_boot_fdt has already established one active simple-framebuffer and
// resolved its optional owner. A DECON link alone has no stride or format.
#ifdef STALLION_RUNTIME_SCREEN
// A region supplied to DECON can be released at DRM commit. The diagnostic
// fixture expects its own static allocation with no allocator or other user.
static int dedicated_surface(const void *dt, int owner, int decon)
{
    return owner >= 0 && !fdt_getprop(dt, decon, "memory-region", NULL) &&
           !fdt_getprop(dt, owner, "size", NULL) &&
           !fdt_getprop(dt, owner, "alloc-ranges", NULL) &&
           !fdt_getprop(dt, owner, "linux,cma-default", NULL) &&
           !fdt_getprop(dt, owner, "linux,dma-default", NULL) &&
           !fdt_getprop(dt, owner, "compatible", NULL);
}

// Additional checks for the captured-tree QEMU screen experiment. A DPP
// phandle identifies a possible source, never a live window or an address.
static int runtime_sources(const void *dt, int decon)
{
    int len;
    const fdt32_t *refs = fdt_getprop(dt, decon, "dpps", &len);
    if (!refs || len != 14 * 4 || !match(dt, decon, "max_win", (uint32_t[]){14}, 1))
        return 0;
    for (uint32_t i = 0; i < 14; ++i) {
        uint32_t handle = fdt32_ld(refs + i);
        int node = fdt_node_offset_by_phandle(dt, handle);
        if (!available_node(dt, node) || !display_target(dt, decon, NULL, node, 0) ||
            !string_is(dt, node, "compatible", "samsung,exynos-dpp") ||
            !match(dt, node, "dpp,id", &i, 1) || mapping_unknown(dt, node) ||
            fdt_getprop(dt, node, "memory-region", NULL))
            return 0;
        if (i == 0 && (node != fdt_path_offset(dt, "/drmdpp@19900000") ||
                       !match(dt, node, "port", (uint32_t[]){0}, 1) ||
                       !match(dt, node, "attr", (uint32_t[]){0x6d0867}, 1)))
            return 0;
    }
    return 1;
}
#endif

static int display_links(const void *dt)
{
    int decon = fdt_path_offset(dt, "/drmdecon@19470000");
    int panel = fdt_path_offset(dt, "/gs-drm-connector/panel@0");
#ifdef STALLION_CP4A
    if (!available_node(dt, decon) || !primary_route(dt) || !display_domain(dt, decon)) return 0;
#endif
    if (!available_node(dt, decon) || !available_node(dt, panel) ||
        !available_node(dt, fdt_parent_offset(dt, panel)) ||
        !string_is(dt, decon, "compatible", "samsung,exynos-decon") ||
        !match(dt, decon, "decon,id", (uint32_t[]){0}, 1) ||
        !string_is(dt, panel, "compatible", "google,gs-staea") ||
        !string_is(dt, panel, "label", "google-staea"))
        return 0;

    int chosen = fdt_path_offset(dt, "/chosen"), fb;
    fdt_for_each_subnode(fb, dt, chosen) {
        if (available_node(dt, fb) && !fdt_node_check_compatible(dt, fb, "simple-framebuffer"))
            break;
    }
    if (fb < 0 || !display_target(dt, fb, "display", decon, 1) ||
        (fdt_getprop(dt, fb, "panel", NULL) && !display_target(dt, fb, "panel", panel, 1)))
        return 0;
#ifdef STALLION_CP4A
    if (mapping_unknown(dt, chosen) || mapping_unknown(dt, fb)) return 0;
#endif
    int len;
    const fdt32_t *link = fdt_getprop(dt, fb, "memory-region", &len);
#ifdef STALLION_RUNTIME_SCREEN
    if (!link || !runtime_sources(dt, decon) || !display_target(dt, fb, "panel", panel, 1))
        return 0;
#endif
    if (!link) return !fdt_getprop(dt, decon, "memory-region", NULL);
    if (len != 4) return 0;
    uint32_t handle = fdt32_ld(link);
#ifdef STALLION_RUNTIME_SCREEN
    if (!dedicated_surface(dt, fdt_node_offset_by_phandle(dt, handle), decon)) return 0;
#endif
#ifdef STALLION_CP4A
    if (mapping_unknown(dt, fdt_node_offset_by_phandle(dt, handle))) return 0;
#endif
    if (fdt_getprop(dt, decon, "memory-region", NULL) &&
        !match(dt, decon, "memory-region", &handle, 1))
        return 0;

    // A second client may own this buffer even if its driver is disabled.
    int p = -1;
    while ((p = fdt_next_node(dt, p, NULL)) >= 0) {
        if (p == fb || p == decon) continue;
        const fdt32_t *refs = fdt_getprop(dt, p, "memory-region", &len);
        if (!refs) continue;
        if (len <= 0 || len % 4) return 0;
        for (int i = 0; i < len / 4; ++i)
            if (fdt32_ld(refs + i) == handle) return 0;
    }
    return p == -FDT_ERR_NOTFOUND;
}

unsigned review_stallion(const void *dt, size_t available, struct boot_fdt *s)
{
    if (read_boot_fdt(dt, available, s)) return BAD_DTB;
    int n;
    const char *model = fdt_getprop(dt, 0, "model", &n);
    static const char mp[] = "ZUMA PRO STALLION MP on ZUMA PRO";
    if (!model || n != sizeof(mp) || memcmp(model, mp, sizeof(mp)) ||
        fdt_node_check_compatible(dt, 0, "google,ZUMA PRO STALLION"))
        return BAD_BOARD;

    unsigned issues = 0;
    int uart = fdt_path_offset(dt, "/uart@10870000");
    int aliases = fdt_path_offset(dt, "/aliases");
    if (uart < 0 || fdt_node_check_compatible(dt, uart, "samsung,exynos-uart") ||
        !string_is(dt, aliases, "uart0", "/uart@10870000") ||
        !string_is(dt, uart, "status", "okay") ||
        !fdt_getprop(dt, uart, "samsung,dbg-uart-ch", &n) || n ||
        !match(dt, uart, "samsung,dbg-uart-baud", (uint32_t[]){115200}, 1) ||
        !match(dt, uart, "samsung,dbg-word-len", (uint32_t[]){8}, 1) ||
        !match(dt, uart, "samsung,fifo-size", (uint32_t[]){256}, 1) ||
        !match(dt, uart, "reg", (uint32_t[]){0, 0x10870000, 0x100}, 3) ||
        !match(dt, uart, "reg-io-width", (uint32_t[]){4}, 1) ||
        !match(dt, uart, "interrupts", (uint32_t[]){0, 641, 4, 0}, 4))
        issues |= BAD_UART;
    const fdt32_t *parent = fdt_getprop(dt, 0, "interrupt-parent", &n);
    int gic = (parent && n == 4) ? fdt_node_offset_by_phandle(dt, fdt32_to_cpu(*parent)) : -1;
    if (gic < 0 || fdt_node_check_compatible(dt, gic, "arm,gic-v3") ||
        !match(dt, gic, "#interrupt-cells", (uint32_t[]){4}, 1) ||
        !match(dt, gic, "reg", (uint32_t[]){0, 0x10400000, 0x10000, 0, 0x10440000, 0x200000}, 6))
        issues |= BAD_GIC;
    int timer = fdt_path_offset(dt, "/timer");
    if (timer < 0 || fdt_node_check_compatible(dt, timer, "arm,armv8-timer") ||
        !match(dt, timer, "clock-frequency", (uint32_t[]){24576000}, 1) ||
        !match(dt, timer, "interrupts", (uint32_t[]){1,13,0xff08,0, 1,14,0xff08,0,
                                                     1,11,0xff08,0, 1,10,0xff08,0}, 16))
        issues |= BAD_TIMER;

    // Compare the four inferred bank extents. No allocation follows a match.
    static const uint64_t bases[] = {0x80000000, 0x880000000ULL, 0x900000000ULL, 0x980000000ULL};
    unsigned seen = 0;
    for (unsigned i = 0; i < s->count; ++i)
        for (unsigned j = 0; j < 4; ++j)
            if (s->memory[i].base == bases[j] && s->memory[i].size == 0x80000000)
                seen |= 1u << j;
    if (s->count != 4 || seen != 15) issues |= INCOMPLETE_RAM;
    // ABL is a deny range even when absent. A different extent or unit
    // address cannot satisfy the pinned Stallion bootloader profile.
    struct boot_range abl = s->reserved[BOOT_ABL];
    if (abl.base != STALLION_ABL_START || abl.size != STALLION_ABL_BYTES ||
        !available_node(dt, fdt_path_offset(dt, STALLION_ABL_NODE)))
        issues |= INCOMPLETE_EXCLUSIONS;
#ifdef STALLION_SEC_PT_BYTES
    // Require the CP4A metadata to agree even if no candidate touches it.
    // These comparisons never authorize reading the underlying secure RAM.
    if (s->reserved[BOOT_SEC_DRAM].base != STALLION_SEC_DRAM_START ||
        s->reserved[BOOT_SEC_DRAM].size != STALLION_SEC_DRAM_BYTES ||
        s->reserved[BOOT_SEC_PT].base != STALLION_SEC_PT_START ||
        s->reserved[BOOT_SEC_PT].size != STALLION_SEC_PT_BYTES)
        issues |= INCOMPLETE_EXCLUSIONS;
#endif
    for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i) {
        struct boot_range r = s->reserved[i];
        if (!r.size || !inside(s, r)) issues |= INCOMPLETE_EXCLUSIONS;
        for (unsigned j = 0; j < i; ++j)
            if (overlap(r, s->reserved[j])) issues |= INCOMPLETE_EXCLUSIONS;
        if (overlap(r, s->framebuffer)) issues |= NO_SCANOUT;
    }
    if (!s->framebuffer.size || (s->framebuffer.base & 3) || !inside(s, s->framebuffer) ||
        !plausible_display_range(s->framebuffer.base, s->framebuffer.size) ||
        s->width != 1080 || s->height != 2424 || s->stride % 4 ||
        memcmp(s->format, "x8r8g8b8", sizeof("x8r8g8b8")) || !display_links(dt))
        issues |= NO_SCANOUT;
    return issues;
}
