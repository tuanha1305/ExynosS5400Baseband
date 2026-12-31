// Compare metadata only. Register values are never used as pointers.
#include <libfdt.h>
#include "Review.h"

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
    for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i) {
        struct boot_range r = s->reserved[i];
        if (!r.size || !inside(s, r)) issues |= INCOMPLETE_EXCLUSIONS;
        for (unsigned j = 0; j < i; ++j)
            if (overlap(r, s->reserved[j])) issues |= INCOMPLETE_EXCLUSIONS;
        if (overlap(r, s->framebuffer)) issues |= NO_SCANOUT;
    }
    if (!s->framebuffer.size || !inside(s, s->framebuffer) ||
        s->width != 1080 || s->height != 2424 || s->stride % 4 ||
        memcmp(s->format, "x8r8g8b8", sizeof("x8r8g8b8")))
        issues |= NO_SCANOUT;
    return issues;
}
