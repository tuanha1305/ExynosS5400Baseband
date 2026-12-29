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
