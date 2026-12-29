#include "phy_internal.h"
#include "tensor_internal.h"

static bool bits(const struct s5400_rc *rc, uint64_t addr, uint32_t clear, uint32_t set)
{
    uint32_t old;
    return rc->read(rc->ctx, addr, &old) && old != UINT32_MAX &&
           rc->write(rc->ctx, addr, (old & ~clear) | set);
}

static enum s5400_result wait_high(const struct s5400_rc *rc, uint64_t addr, uint32_t mask)
{
    for (unsigned i = 0; i < 10000; ++i) {
        uint32_t v;
        rc->delay_us(rc->ctx, 10);
        if (!rc->read(rc->ctx, addr, &v) || v == UINT32_MAX)
            return S5400_IO_ERROR;
        if (v & mask)
            return S5400_OK;
    }
    return S5400_TIMEOUT;
}

/* Zuma channel 0 only. Keep PERST asserted through calibration. */
enum s5400_result s5400_pixel_phy(struct s5400_pixel *s, bool runtime)
{
    const struct s5400_pixel_ops *ops = s->ops;
    const struct s5400_rc *rc = &ops->rc;
    const struct s5400_pixel_profile *p = &rc->board->pixel;
    uint64_t phy = p->phy.base, ext = p->udbg.base, elbi = rc->board->elbi.base;
    void *ctx = rc->ctx;
    uint32_t ltssm;
    if (!ops->enable(ctx, runtime) ||
        !rc->read(ctx, elbi + 0x54, &ltssm) || ltssm ||
        !rc->write(ctx, phy + 0x32c, 3) ||
        !bits(rc, ext + 0xc710, 2, 0) || !bits(rc, ext + 0xc700, 2, 0))
        return S5400_IO_ERROR;
    enum s5400_result status = wait_high(rc, ext + 0xc704, 8);
    if (status != S5400_OK)
        return status;

    if (!bits(rc, p->soc.base + 0x4004, 4, 0) ||
        !bits(rc, p->soc.base + 0x4004, 0, 0x30) ||
        !rc->write(ctx, elbi + 0x80, 4) ||
        !rc->write(ctx, elbi + 0x3a4, 15) || !rc->write(ctx, elbi + 0x3a4, 13))
        return S5400_IO_ERROR;
    rc->delay_us(ctx, 10);
    if (!rc->write(ctx, elbi + 0x3a4, 15))
        return S5400_IO_ERROR;
    rc->delay_us(ctx, 10);

    for (unsigned i = 0; i < 2; ++i) {
        if (!rc->write(ctx, elbi + 0x1404, 1u - i) ||
            !rc->write(ctx, elbi + 0x1408, 1u - i) ||
            !rc->write(ctx, elbi + 0x1400, 1u - i))
            return S5400_IO_ERROR;
    }
    if (!rc->write(ctx, elbi + 0x3d8, 1) || !ops->tune(ctx, p, 2) ||
        !rc->write(ctx, elbi + 0x1404, 1))
        return S5400_IO_ERROR;
    rc->delay_us(ctx, 10);
    if (!rc->write(ctx, elbi + 0x1408, 1) || !rc->write(ctx, elbi + 0x1400, 1))
        return S5400_IO_ERROR;

    /* The two-lane reference checks PLL, CDR and offset from lane 1's base
     * even when the subsequent ROM link negotiates only one lane. */
    uint64_t last = phy + 0x1000;
    status = wait_high(rc, last + 0xa80, 1);
    if (status == S5400_OK)
        status = wait_high(rc, last + 0x15c0, 0x10);
    if (status == S5400_OK)
        status = wait_high(rc, last + 0x140c, 0x80);
    if (status != S5400_OK)
        return status;
    if (!bits(rc, ext + 0xc710, 0, 0x300) || !rc->write(ctx, last + 0x32c, 0) ||
        !rc->write(ctx, elbi + 0x1078, 1) || !ops->host_ready(ctx, runtime) ||
        !s5400_tensor_coherent(s) ||
        !bits(rc, ext + 0xc800, 0x60, 0) || !rc->write(ctx, phy + 0x32c, 0) ||
        !rc->write(ctx, rc->board->dbi.base + 0x890, 0x12000))
        return S5400_IO_ERROR;
    return S5400_OK;
}
