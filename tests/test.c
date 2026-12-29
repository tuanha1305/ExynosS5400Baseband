#include "S5400.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

static int boot_arg, logs;
#ifdef __cplusplus
extern "C" {
#endif
int PE_parse_boot_argn(const char *name, void *dst, int size)
{
    assert(strcmp(name, "s5400-probe") == 0 && size == (int)sizeof(int));
    *(int *)dst = boot_arg;
    return boot_arg != 0;
}

void kprintf(const char *format, ...)
{
    assert(strstr(format, "[s5400]"));
    ++logs;
}
#ifdef __cplusplus
}
#endif

struct fixture {
    uint32_t root[64], ep[64];
    int calls, ep_calls, fail;
};

static bool read32(void *ctx, enum s5400_target target, uint16_t offset, uint32_t *v)
{
    struct fixture *f = (struct fixture *)ctx;
    assert(offset < 256 && !(offset & 3));
    if (target == S5400_ENDPOINT) {
        assert(offset == 0 || offset == 8);
        ++f->ep_calls;
    }
    if (++f->calls == f->fail)
        return false;
    *v = (target == S5400_ENDPOINT ? f->ep : f->root)[offset / 4];
    return true;
}

static void probe_test(const struct s5400_board *b)
{
    struct fixture f;
    memset(&f, 0, sizeof f);
    f.root[1] = 1u << 20;
    f.root[0x34/4] = 0x40;
    f.root[0x40/4] = 0x6001;
    f.root[0x60/4] = 0x00420010;
    f.root[0x6c/4] = (1u << 20) | 0x23;
    f.root[0x70/4] = 0x20230000;
    f.ep[0] = 0x1234144d; /* synthetic device ID */
    f.ep[2] = 0x07800001;
    struct s5400_host h = { b->overlay_id, b->revision, b->channel,
                            b->dbi, b->config, &f, read32 };
    struct s5400_report r;
    assert(s5400_probe(NULL, &r) == S5400_NO_HOST);
    assert(s5400_probe(&h, NULL) == S5400_INVALID);
    h.channel = 1;
    assert(s5400_probe(&h, &r) == S5400_BOARD_MISMATCH);
    h.channel = 0;
    h.config.size = 0;
    assert(s5400_probe(&h, &r) == S5400_BOARD_MISMATCH);
    h.config = b->config;
    h.dbi.base = UINT64_MAX;
    assert(s5400_probe(&h, &r) == S5400_BOARD_MISMATCH);
    h.dbi = b->dbi;
    ++h.revision;
    assert(s5400_probe(&h, &r) == S5400_BOARD_MISMATCH);
    --h.revision;
    boot_arg = logs = 0;
    assert(s5400_xnu_probe(&h) == S5400_DISABLED);
    boot_arg = 2;
    assert(s5400_xnu_probe(&h) == S5400_DISABLED);
    assert(f.calls == 0 && !logs);
    boot_arg = 1;
    assert(s5400_xnu_probe(&h) == S5400_OK && logs == 1);
    f.ep_calls = 0;

    f.root[0x40/4] = 0x4001;
    assert(s5400_probe(&h, &r) == S5400_BAD_CONFIG);
    f.root[0x40/4] = 0x6101;
    assert(s5400_probe(&h, &r) == S5400_BAD_CONFIG);
    f.root[0x40/4] = 0xfc01;
    f.root[63] = 0x00420010;
    assert(s5400_probe(&h, &r) == S5400_BAD_CONFIG);
    f.root[0x40/4] = 0x6001;
    f.root[0x70/4] = 0x00230000;
    assert(s5400_probe(&h, &r) == S5400_LINK_DOWN);
    f.root[0x70/4] = 0x28230000;
    assert(s5400_probe(&h, &r) == S5400_LINK_DOWN);
    assert(f.ep_calls == 0);
    f.root[0x70/4] = 0x20230000;
    for (int i = 1; i <= 8; ++i) {
        f.calls = 0;
        f.fail = i;
        assert(s5400_probe(&h, &r) == S5400_IO_ERROR);
        assert(f.calls == i);
    }
    f.fail = 0;
    f.ep[0] = UINT32_MAX;
    assert(s5400_probe(&h, &r) == S5400_NO_ENDPOINT);
    f.ep[0] = 0x12341abc;
    assert(s5400_probe(&h, &r) == S5400_UNEXPECTED_ENDPOINT);
    f.ep[0] = 0x1234144d;
    assert(s5400_probe(&h, &r) == S5400_OK);
    assert(r.vendor == 0x144d && r.device == 0x1234 && r.class_code == 0x078000);
    assert(r.speed == 3 && r.width == 2);
    struct fixture copy = f;
    assert(s5400_probe_mapped(&h, f.root, NULL, &r) == S5400_NO_HOST);
    assert(s5400_probe_mapped(&h, f.root, f.ep, &r) == S5400_OK);
    assert(r.vendor == 0x144d && r.speed == 3 && r.width == 2);
    assert(memcmp(&copy, &f, sizeof f) == 0);
}

static void set_cursor(uint8_t *p, unsigned n)
{
    p[0] = (uint8_t)n;
    p[1] = (uint8_t)(n >> 8);
    p[2] = p[3] = 0;
}

static void fmt_test(const struct s5400_board *b)
{
    uint8_t ipc[0x3000] = {0}, dst[2048], src[2048], buf[2048];
    uint8_t *rx = ipc + 0x2000;
    const uint8_t golden[] = {0xcd,0xab,0x34,0x12,0,0xc0,15,0,245,7,0,0,1,2,3,0};
    for (size_t i = 0; i < sizeof src; ++i)
        src[i] = (uint8_t)(i + 1);
    size_t used = 0;
    uint32_t tail;
    struct s5400_frame frame;
    assert(s5400_fmt_encode(b, 245, 0x1234, 7, src, 3, buf, 16, &used) == S5400_OK);
    assert(used == 16 && !memcmp(golden, buf, 16));
    assert(s5400_fmt_encode(b, 247, 0, 0, src, 0, buf, 16, &used) == S5400_INVALID);
    assert(s5400_fmt_encode(b, 245, 0, 0, src, SIZE_MAX, buf, 16, &used) == S5400_INVALID);
    assert(s5400_fmt_encode(b, 245, 0, 0, src, 3, buf, 15, &used) == S5400_NO_SPACE);
    assert(!used);
#define PEEK(n, cap) s5400_fmt_peek(b, ipc, (n), &frame, dst, (cap), &tail)
    assert(PEEK(sizeof ipc, sizeof dst) == S5400_INCOMPLETE);
    set_cursor(ipc + 16, 4096);
    assert(PEEK(sizeof ipc, sizeof dst) == S5400_BAD_FRAME);
    set_cursor(ipc + 16, 16);
    memcpy(rx, golden, 16);
    assert(PEEK(sizeof ipc - 1, sizeof dst) == S5400_INCOMPLETE);
    assert(PEEK(sizeof ipc, 2) == S5400_NO_SPACE && !tail);
    rx[0] = 0;
    assert(PEEK(sizeof ipc, 3) == S5400_BAD_FRAME);
    rx[0] = 0xcd;
    rx[6] = 11;
    assert(PEEK(sizeof ipc, 3) == S5400_BAD_FRAME);
    rx[6] = 15;
    rx[5] = 0x81;
    assert(PEEK(sizeof ipc, 3) == S5400_OK && frame.fragment == 0x8100);
    set_cursor(ipc + 16, 15);
    assert(PEEK(sizeof ipc, 3) == S5400_INCOMPLETE);
    for (unsigned n = 0; n <= 2036; ++n) {
        uint8_t ch = (uint8_t)(245 + (n & 1));
        unsigned start = 4095 - n;
        assert(s5400_fmt_encode(b, ch, (uint16_t)n, 255, src, n, buf, sizeof buf, &used) == S5400_OK);
        assert(used % 8 == 0 && used >= n + 12 && used < n + 20);
        for (size_t i = 0; i < used; ++i)
            rx[(start + i) % 4096] = buf[i];
        unsigned head = (start + (unsigned)used) % 4096;
        set_cursor(ipc + 16, head);
        set_cursor(ipc + 20, start);
        assert(PEEK(sizeof ipc, n) == S5400_OK);
        assert(frame.payload_size == n && frame.sequence == n && tail == head);
        assert(frame.channel == ch && frame.channel_sequence == 255);
        assert(frame.wire_size == used && frame.fragment == 0xc000);
        assert(!memcmp(dst, src, n));
        assert(ipc[20] == (uint8_t)start && ipc[21] == (uint8_t)(start >> 8));
    }
#undef PEEK
}

#include "transport.inc"
#include "boot.inc"
#include "pixel.inc"
#include "adt.inc"

int main(void)
{
    assert(!s5400_board_lookup(0x61305, 0x10000));
    assert(!s5400_board_lookup(0x60806, 0));
    const uint32_t ids[] = {0x60806, 0x61306};
    for (unsigned i = 0; i < 2; ++i) {
        const struct s5400_board *b = s5400_board_lookup(ids[i], 0x10000);
        assert(b && b->ipc.base == 0xea400000 && b->rx_size == 4096);
        probe_test(b);
        boot_test(b);
        pixel_test(b);
        adt_test(b);
        fmt_test(b);
        transport_test(b);
        printf("%s: PCIe, 2037 FMT lengths and CPIF loopback passed\n", b->name);
    }
    return 0;
}
