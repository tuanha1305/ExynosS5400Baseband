#include "S5400Xnu.h"
#include "xnu_internal.h"

/* The archive can be built outside the kernel tree. Use XNU declarations
 * directly when compiling this file in a board's kernel build. */
#if defined(KERNEL)
#include <pexpert/pexpert.h>
#else
extern int PE_parse_boot_argn(const char *name, void *value, int size);
extern void kprintf(const char *format, ...);
#endif

bool s5400_xnu_probe_enabled(void)
{
    int enabled = 0;
    return PE_parse_boot_argn("s5400-probe", &enabled, sizeof(enabled)) && enabled == 1;
}

enum s5400_result s5400_xnu_rc_inspect(const struct s5400_rc *rc)
{
    if (!s5400_xnu_probe_enabled())
        return S5400_DISABLED;
    struct s5400_report report;
    return s5400_xnu_log_rc(rc, &report);
}

enum s5400_result s5400_xnu_log_rc(const struct s5400_rc *rc, struct s5400_report *out)
{
    enum s5400_result result = s5400_rc_inspect(rc, out);
    kprintf("[s5400] channel=0 cfg0 rc=%u status=%04x pci=%04x:%04x class=%06x\n",
            (unsigned)result, (unsigned)out->link_status, (unsigned)out->vendor,
            (unsigned)out->device, out->class_code);
    return result;
}

enum s5400_result s5400_xnu_probe(const struct s5400_host *host)
{
    if (!s5400_xnu_probe_enabled())
        return S5400_DISABLED;

    struct s5400_report report;
    enum s5400_result result = s5400_probe(host, &report);
    kprintf("[s5400] overlay=%x rev=%x rc=%u status=%04x gen=%u lanes=%u "
            "pci=%04x:%04x class=%06x\n",
            host ? host->overlay_id : 0u, host ? host->revision : 0u,
            (unsigned)result, (unsigned)report.link_status,
            (unsigned)report.speed, (unsigned)report.width,
            (unsigned)report.vendor, (unsigned)report.device, report.class_code);
    return result;
}

enum s5400_result s5400_xnu_pixel_start(struct s5400_pixel *session,
                                        const struct s5400_pixel_ops *ops,
                                        struct s5400_boot_report *out)
{
    if (!out)
        return S5400_INVALID;
    *out = (struct s5400_boot_report){0};
    if (!session || !ops || !ops->rc.board)
        return S5400_INVALID;
    enum s5400_result status = s5400_xnu_admit(ops->rc.board);
    if (status != S5400_OK)
        return status;
    return s5400_pixel_start(session, ops, out);
}

static bool page_read(void *ctx, uint64_t addr, uint32_t *value)
{
    const struct s5400_xnu_page *const *pages = ctx;
    if (addr & 3)
        return false;
    for (unsigned i = 0; i < 4; ++i) {
        uint64_t offset = addr - pages[i]->physical;
        if (offset < 4096) {
            *value = pages[i]->words[offset / 4];
#if defined(__aarch64__)
            __asm__ volatile("dmb oshld" ::: "memory");
#endif
            return true;
        }
    }
    return false;
}

enum s5400_result s5400_xnu_inspect_pages(const struct s5400_xnu_pages *p, struct s5400_report *out)
{
    if (!out)
        return S5400_INVALID;
    *out = (struct s5400_report){0};
    if (!s5400_xnu_probe_enabled())
        return S5400_DISABLED;
    if (!p)
        return S5400_NO_HOST;
    const struct s5400_board *b = s5400_xnu_adt_board(p->dtbo_id, p->dtbo_rev);
    if (!b)
        return S5400_BOARD_MISMATCH;
    const struct s5400_xnu_page *pages[] = {&p->elbi, &p->dbi, &p->atu0, &p->cfg0};
    const uint64_t bases[] = {b->elbi.base, b->dbi.base, b->dbi.base + 0x300000, b->config.base};
    for (unsigned i = 0; i < 4; ++i) {
        uintptr_t v = (uintptr_t)pages[i]->words;
        if (!v || (v & 3) || v > UINTPTR_MAX - 4095 || pages[i]->length < 4096 ||
            pages[i]->physical != bases[i])
            return S5400_INVALID;
        for (unsigned j = 0; j < i; ++j) {
            uintptr_t other = (uintptr_t)pages[j]->words;
            if (v <= other + 4095 && other <= v + 4095)
                return S5400_INVALID;
        }
    }
    struct s5400_rc rc = {b, pages, page_read, NULL, NULL};
    return s5400_xnu_log_rc(&rc, out);
}
