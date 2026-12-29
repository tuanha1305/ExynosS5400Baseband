/* Host-only bridge to Apple's original SecureDT reader. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <pexpert/device_tree.h>
#include "S5400Xnu.h"

static int boot_arg = 1;
#include "boot.inc"
#include "pixel.inc"
#include "tensor.inc"
#include "stallion.inc"
#include "xnu_bus.inc"

int PE_parse_boot_argn(const char *name, void *dst, int size)
{
    assert(strcmp(name, "s5400-probe") == 0 && size == (int)sizeof(int));
    *(int *)dst = boot_arg;
    return 1;
}

void kprintf(const char *format, ...)
{
    assert(strstr(format, "[s5400]"));
}

int main(int argc, char **argv)
{
    static uint8_t tree[16 * 1024 * 1024];
    static uint32_t registers[4][1024];
    assert(argc == 4);
    FILE *in = fopen(argv[1], "rb");
    assert(in);
    size_t len = fread(tree, 1, sizeof tree, in);
    assert(len && !ferror(in) && fgetc(in) == EOF);
    fclose(in);
    SecureDTInit(tree, len);
    uint32_t id = strcmp(argv[2], "komodo") == 0 ? 0x60806 : 0x61306;
    assert(s5400_xnu_adt_board(id, 0x10000));
    assert(!s5400_xnu_adt_board(id == 0x60806 ? 0x61306 : 0x60806, 0x10000));
    struct s5400_xnu_pages p = {
        id, 0x10000,
        {0x12100000, registers[0], 4096}, {0x12400000, registers[1], 4096},
        {0x12700000, registers[2], 4096}, {0x40ffe000, registers[3], 4096}
    };
    struct s5400_report report;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_LINK_DOWN);
    registers[0][0x2c8/4] = 0x11;
    uint32_t *dbi = registers[1];
    dbi[1] = 1u << 20;
    dbi[6] = 0x10100;
    dbi[0x34/4] = 0x70;
    dbi[0x70/4] = 0x00420010;
    dbi[0x7c/4] = 0x100023;
    dbi[0x80/4] = 0x20230000;
    const uint32_t route[] = {4, 0x80000000, 0x40ffe000, 0, 0x40ffffff, 0x1000000, 0};
    memcpy(registers[2], route, sizeof route);
    registers[3][0] = 0x1234144d;
    registers[3][2] = 0x07800001;
    assert(s5400_xnu_inspect_pages(&p, &report) == S5400_OK);
    assert(report.device == 0x1234 && report.width == 2 && report.speed == 3);
    printf("%s: Apple SecureDT lookup and simulated Gen3 x2 probe passed\n", argv[2]);
    struct pixel_fixture f;
    const struct s5400_board *b = s5400_board_lookup(id, 0x10000);
    reset_fixture(&f, b);
    struct s5400_pixel_ops ops = pixel_ops(b, &f);
    ops.reset = S5400_RESET_NORMAL;
    struct s5400_pixel session = {0};
    struct s5400_boot_report r;
    enum s5400_result result = s5400_xnu_pixel_start(&session, &ops, &r);
    if (strcmp(argv[3], "managed") == 0) {
        assert(result == S5400_OK && r.phase == S5400_ONLINE && f.flushes == 3);
        assert(s5400_pixel_stop(&session) && !f.mapped);
        bus_test(b);
        tensor_test(b);
        stallion_test(b, true);
        puts("Simulated board-managed startup and shutdown passed");
    } else {
        struct s5400_xnu_bus bus = {0};
        assert(s5400_xnu_bus_open(&bus, b, 4096, fake_ipc, fake_msi) == S5400_DISABLED && !map_depth);
        assert(result == S5400_DISABLED && !f.verified && !f.boot.accesses);
        stallion_test(b, false);
        puts("Diagnostic tree blocked cold startup before hardware access");
    }
    return 0;
}
