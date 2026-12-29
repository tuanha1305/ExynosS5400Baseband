#include "S5400Xnu.h"
#include "xnu_internal.h"

#ifdef KERNEL
#include <pexpert/device_tree.h>
#else
typedef const struct OpaqueDTEntry *DTEntry;
enum { kSuccess = 1 };
extern int SecureDTLookupEntry(DTEntry root, const char *path, DTEntry *found);
extern int SecureDTGetProperty(DTEntry entry, const char *key, const void **data, unsigned *len);
#endif

/* ADT properties are little-endian and may be only four-byte aligned. */
static bool same(DTEntry entry, const char *key, const void *expected, unsigned size)
{
    const void *raw = NULL;
    unsigned len = 0;
    if (SecureDTGetProperty(entry, key, &raw, &len) != kSuccess || !raw || len != size)
        return false;
    const uint8_t *a = raw, *b = expected;
    for (unsigned i = 0; i < size; ++i)
        if (a[i] != b[i])
            return false;
    return true;
}

static bool window(DTEntry node, const char *key, const struct s5400_window *w)
{
    const uint64_t pair[] = {w->base, w->size};
    return same(node, key, pair, sizeof pair);
}

static bool boot_layout(DTEntry node, const struct s5400_board *b)
{
    const struct s5400_pixel_profile *p = &b->pixel;
    const uint64_t gpio[] = {p->power.con & ~4095u, p->partial_n.con & ~4095u,
                             p->cp_wake.con & ~4095u, p->perst_n.con & ~4095u};
    return same(node, "gpio-pages", gpio, sizeof gpio) &&
           window(node, "phy-physical", &p->phy) &&
           window(node, "pcs-physical", &p->pcs) &&
           window(node, "soc-physical", &p->soc) &&
           window(node, "udbg-physical", &p->udbg) &&
           window(node, "pmu-physical", &p->pmu) &&
           same(node, "pmu-offset", &p->pmu_offset, sizeof p->pmu_offset) &&
           window(node, "sysreg-physical", &p->sysreg) &&
           same(node, "msi-spi", &p->msi_spi, sizeof p->msi_spi) &&
           window(node, "pcie-memory-physical", &p->memory) &&
           window(node, "sysmmu-physical", &p->sysmmu) &&
           window(node, "ipc-physical", &b->ipc) &&
           window(node, "msi-physical", &b->msi) &&
           window(node, "uplink-physical", &p->uplink) &&
           window(node, "voice-physical", &p->voice) &&
           window(node, "gnss-physical", &p->gnss) &&
           window(node, "dl-control-physical", &p->downlink_control);
}

static const struct s5400_board *match_adt(uint32_t id, uint32_t rev, bool *enabled)
{
    const struct s5400_board *b = s5400_board_lookup(id, rev);
    DTEntry root = NULL, bus = NULL, node = NULL;
    if (!b || SecureDTLookupEntry(NULL, "/", &root) != kSuccess || !root ||
        SecureDTLookupEntry(NULL, "/arm-io", &bus) != kSuccess || !bus ||
        SecureDTLookupEntry(NULL, "/arm-io/s5400", &node) != kSuccess || !node)
        return NULL;
    static const char stallion[] = "google,stallion\0google,zumapro";
    static const char komodo[] = "google,komodo\0google,zumapro";
    static const char device[] = "google,zumapro-s5400";
    static const char disabled[] = "disabled", okay[] = "okay";
    static const uint64_t ranges[] = {0, 0x10000000, 0x10000000};
    const uint32_t cells = 2;
    const uint64_t reg[] = {b->elbi.base - ranges[1], b->elbi.size,
                            b->dbi.base - ranges[1], b->dbi.size};
    const uint64_t cfg[] = {b->config.base, b->config.size};
    bool match = (id == 0x61306 && same(root, "compatible", stallion, sizeof stallion)) ||
                 (id == 0x60806 && same(root, "compatible", komodo, sizeof komodo));
    if (!match || !same(bus, "ranges", ranges, sizeof ranges) ||
        !same(bus, "#address-cells", &cells, sizeof cells) ||
        !same(bus, "#size-cells", &cells, sizeof cells) ||
        !same(node, "compatible", device, sizeof device) ||
        !same(node, "dtbo-id", &id, sizeof id) || !same(node, "dtbo-rev", &rev, sizeof rev) ||
        !same(node, "pcie-channel", &b->channel, sizeof b->channel) ||
        !same(node, "reg", reg, sizeof reg) || !same(node, "cfg0-physical", cfg, sizeof cfg))
        return NULL;
    *enabled = same(node, "status", okay, sizeof okay);
    if (*enabled ? !boot_layout(node, b) : !same(node, "status", disabled, sizeof disabled))
        return NULL;
    return b;
}

const struct s5400_board *s5400_xnu_adt_board(uint32_t id, uint32_t rev)
{
    bool enabled;
    return match_adt(id, rev, &enabled);
}

enum s5400_result s5400_xnu_admit(const struct s5400_board *b)
{
    bool enabled = false;
    if (!b || match_adt(b->overlay_id, b->revision, &enabled) != b)
        return S5400_BOARD_MISMATCH;
    return enabled ? S5400_OK : S5400_DISABLED;
}

bool s5400_stallion_platform(const struct s5400_board *b)
{
    DTEntry gic = NULL, mmu = NULL, psci = NULL, cpu = NULL;
    static const uint64_t regs[] = {0x400000, 0x10000, 0x440000, 0x200000};
    const uint64_t domain[] = {b->pixel.sysmmu.base - 0x10000000, b->pixel.sysmmu.size};
    const uint32_t hsi = 1, fault = 424, timer = 24576000, boot_cpu = 0;
    return SecureDTLookupEntry(NULL, "/arm-io/intc", &gic) == kSuccess && gic &&
           same(gic, "compatible", "arm,gic-v3", sizeof "arm,gic-v3") &&
           same(gic, "reg", regs, sizeof regs) &&
           SecureDTLookupEntry(NULL, "/arm-io/pcie-sysmmu", &mmu) == kSuccess && mmu &&
           same(mmu, "compatible", "samsung,pcie-sysmmu", sizeof "samsung,pcie-sysmmu") &&
           same(mmu, "reg", domain, sizeof domain) &&
           same(mmu, "hsi-block", &hsi, sizeof hsi) &&
           same(mmu, "fault-spi", &fault, sizeof fault) &&
           SecureDTLookupEntry(NULL, "/psci", &psci) == kSuccess && psci &&
           same(psci, "compatible", "arm,psci-1.0", sizeof "arm,psci-1.0") &&
           same(psci, "method", "smc", sizeof "smc") &&
           SecureDTLookupEntry(NULL, "/cpus/cpu0", &cpu) == kSuccess && cpu &&
           same(cpu, "reg", &boot_cpu, sizeof boot_cpu) &&
           same(cpu, "timebase-frequency", &timer, sizeof timer);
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
