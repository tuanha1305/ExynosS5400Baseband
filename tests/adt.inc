#include "S5400Xnu.h"
#include "tensor.inc"
#include "stallion.inc"
#include "xnu_bus.inc"

struct OpaqueDTEntry { unsigned index; };
static const struct OpaqueDTEntry entries[] = {{0}, {1}, {2}, {3}, {4}, {5}, {6}};
static const char *const paths[] = {"/", "/arm-io", "/arm-io/s5400",
    "/arm-io/intc", "/arm-io/pcie-sysmmu", "/psci", "/cpus/cpu0"};
static unsigned lookups;
static uint32_t fixture_id;
static const char *short_prop;
static bool missing_node;
static const char *status_override;

#ifdef __cplusplus
extern "C" {
#endif
int SecureDTLookupEntry(const struct OpaqueDTEntry *root, const char *path,
                        const struct OpaqueDTEntry **out)
{
    ++lookups;
    assert(!root);
    for (unsigned i = 0; i < sizeof paths / sizeof paths[0]; ++i) {
        if (strcmp(paths[i], path) == 0 && !(missing_node && i == 2)) {
            *out = &entries[i];
            return 1;
        }
    }
    return -1;
}

int SecureDTGetProperty(const struct OpaqueDTEntry *entry, const char *name,
                        const void **data, unsigned *size)
{
    if (status_override && entry->index == 2 && strcmp(name, "status") == 0) {
        *data = status_override;
        *size = (unsigned)strlen(status_override) + 1;
        return 1;
    }
    static const struct {
        uint32_t board;
        unsigned index;
        const char *key;
        unsigned length;
        uint8_t value[32];
    } props[] = {
#include "adt_fixture.h"
    };
    for (size_t i = 0; i < sizeof props / sizeof props[0]; ++i) {
        if (props[i].board == fixture_id && entry->index == props[i].index &&
            strcmp(name, props[i].key) == 0) {
            *data = props[i].value;
            *size = props[i].length;
            if (short_prop && strcmp(short_prop, name) == 0)
                --*size;
            return 1;
        }
    }
    return -1;
}
#ifdef __cplusplus
}
#endif

static void adt_test(const struct s5400_board *b)
{
    static uint32_t pages[4][1024];
    memset(pages, 0, sizeof pages);
    struct s5400_xnu_pages p = {
        b->overlay_id, b->revision,
        {0x12100000, pages[0], 4096}, {0x12400000, pages[1], 4096},
        {0x12700000, pages[2], 4096}, {0x40ffe000, pages[3], 4096}
    };
    struct s5400_report report;
    lookups = 0;
    boot_arg = 0;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_DISABLED && !lookups);
    boot_arg = 1;
    fixture_id = b->overlay_id == 0x61306 ? 0x60806 : 0x61306;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_BOARD_MISMATCH);
    fixture_id = b->overlay_id;
    missing_node = true;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_BOARD_MISMATCH);
    missing_node = false;
    const char *const keys[] = {"compatible", "ranges", "#address-cells", "#size-cells", "status",
                                "dtbo-id", "dtbo-rev", "pcie-channel", "reg", "cfg0-physical"};
    for (size_t i = 0; i < sizeof keys / sizeof keys[0]; ++i) {
        short_prop = keys[i];
        assert(!s5400_xnu_adt_board(p.dtbo_id, p.dtbo_rev));
    }
    short_prop = NULL;
    assert(s5400_xnu_adt_board(p.dtbo_id, p.dtbo_rev) == b);
    p.cfg0.length = 4095;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_INVALID);
    p.cfg0.length = 4096;
    p.cfg0.words = pages[2] + 1;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_INVALID);
    p.cfg0.words = pages[3];
    p.cfg0.physical += 4;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_INVALID);
    p.cfg0.physical -= 4;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_LINK_DOWN);
    struct boot_fixture f;
    memset(&f, 0, sizeof f);
    assert(prepare(&f, false));
    memcpy(pages[1], f.dbi, sizeof f.dbi);
    memcpy(pages[3], f.ep, sizeof f.ep);
    pages[0][0x2c8/4] = 0x11;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_BAD_CONFIG);
    const uint32_t route[] = {4, 0x80000000, 0x40ffe000, 0, 0x40ffffff, 0x1000000, 0};
    memcpy(pages[2], route, sizeof route);
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_OK);
    assert(report.device == 0x1234 && report.vendor == 0x144d && report.width == 1);
    struct pixel_fixture hardware;
    reset_fixture(&hardware, b);
    struct s5400_pixel_ops ops = pixel_ops(b, &hardware);
    ops.reset = S5400_RESET_NORMAL;
    struct s5400_pixel session;
    memset(&session, 0, sizeof session);
    struct s5400_boot_report r;
    status_override = "disabled";
    assert(s5400_xnu_pixel_start(&session, &ops, &r) == S5400_DISABLED);
    stallion_test(b, false);
    status_override = "unknown";
    assert(s5400_xnu_pixel_start(&session, &ops, &r) == S5400_BOARD_MISMATCH);
    status_override = "okay";
    const char *const windows[] = {"gpio-pages", "phy-physical", "pcs-physical", "soc-physical",
        "udbg-physical", "pmu-physical", "pmu-offset", "sysreg-physical", "msi-spi",
        "pcie-memory-physical", "sysmmu-physical", "ipc-physical",
        "msi-physical", "uplink-physical", "voice-physical", "gnss-physical", "dl-control-physical"};
    for (size_t i = 0; i < sizeof windows / sizeof windows[0]; ++i) {
        short_prop = windows[i];
        assert(s5400_xnu_pixel_start(&session, &ops, &r) == S5400_BOARD_MISMATCH);
    }
    short_prop = NULL;
    assert(!hardware.boot.accesses && !hardware.verified);
    assert(s5400_xnu_pixel_start(&session, &ops, &r) == S5400_OK && r.phase == S5400_ONLINE);
    assert(hardware.flushes == 3 && s5400_pixel_stop(&session));
    bus_test(b);
    tensor_test(b);
    if (b->overlay_id == 0x61306) {
        const char *const keys[] = {"hsi-block", "fault-spi", "method", "timebase-frequency"};
        for (unsigned i = 0; i < sizeof keys / sizeof keys[0]; ++i) {
            short_prop = keys[i];
            stallion_reject(b);
        }
        short_prop = NULL;
    }
    stallion_test(b, true);
    status_override = NULL;
    printf("%s: ADT, XNU probe, BAR0 and simulated cold start passed\n", b->name);
}
