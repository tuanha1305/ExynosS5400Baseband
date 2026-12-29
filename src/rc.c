#include "rc_internal.h"

/* Zuma DesignWare root complex. Only outbound region zero (CFG0) belongs
 * to this code. BAR memory routing and inbound DMA remain board-owned. */
#define LTSSM_ENABLE 0x54u
#define XFER_PENDING 0x74u
#define LINK_STATE 0x2c8u
#define L0 0x11u
#define ATU0 0x300000u
#define ENABLE (1u << 31)
#define CFG0 4u
#define BUS1 0x01000000u

static bool valid(const struct s5400_rc *rc)
{
    return rc && rc->read && rc->board &&
           s5400_board_lookup(rc->board->overlay_id, rc->board->revision) == rc->board;
}

static enum s5400_result link(const struct s5400_rc *rc)
{
    uint32_t v;
    if (!rc->read(rc->ctx, rc->board->elbi.base + LINK_STATE, &v) || v == UINT32_MAX)
        return S5400_IO_ERROR;
    return (v & 63) == L0 ? S5400_OK : S5400_LINK_DOWN;
}

static enum s5400_result route(const struct s5400_rc *rc)
{
    const struct s5400_board *b = rc->board;
    uint32_t v;
    if (!rc->read(rc->ctx, b->dbi.base + 0x18, &v))
        return S5400_IO_ERROR;
    if ((v & 0xffff) != 0x100 || !(v & 0xff0000))
        return S5400_BAD_CONFIG;
    /* A 4 KiB CFG0 page or the full DT window may already be installed. */
    uint64_t base = b->config.base;
    uint32_t expected[] = { CFG0, ENABLE, (uint32_t)base, (uint32_t)(base >> 32),
                            (uint32_t)(base + b->config.size - 1), BUS1, 0 };
    for (unsigned i = 0; i < 7; ++i) {
        if (!rc->read(rc->ctx, b->dbi.base + ATU0 + 4u * i, &v))
            return S5400_IO_ERROR;
        if (i == 4 && v == (uint32_t)(base + 4095))
            continue;
        if (v != expected[i])
            return S5400_BAD_CONFIG;
    }
    return S5400_OK;
}

static bool config_read(void *ctx, enum s5400_target target, uint16_t off, uint32_t *v)
{
    const struct s5400_rc *rc = ctx;
    if (off > 0xfc || (off & 3))
        return false;
    if (target == S5400_ROOT)
        return rc->read(rc->ctx, rc->board->dbi.base + off, v);
    if (target != S5400_ENDPOINT || link(rc) != S5400_OK)
        return false;
    return rc->read(rc->ctx, rc->board->config.base + off, v);
}

static struct s5400_host host(struct s5400_rc *rc)
{
    const struct s5400_board *b = rc->board;
    struct s5400_host h = { b->overlay_id, b->revision, b->channel, b->dbi,
                            b->config, rc, config_read };
    return h;
}

enum s5400_result s5400_rc_inspect(const struct s5400_rc *rc, struct s5400_report *out)
{
    if (!out)
        return S5400_INVALID;
    *out = (struct s5400_report){0};
    if (!valid(rc))
        return S5400_NO_HOST;
    enum s5400_result status = link(rc);
    if (status != S5400_OK)
        return status;
    status = route(rc);
    if (status != S5400_OK)
        return status;
    struct s5400_rc copy = *rc;
    struct s5400_host h = host(&copy);
    return s5400_probe(&h, out);
}

static bool update(const struct s5400_rc *rc, uint32_t off, uint32_t mask, uint32_t bits)
{
    uint64_t addr = rc->board->dbi.base + off;
    uint32_t v;
    if (!rc->read(rc->ctx, addr, &v) || v == UINT32_MAX)
        return false;
    return rc->write(rc->ctx, addr, (v & ~mask) | bits);
}

enum s5400_result s5400_rc_train(const struct s5400_rc *rc, bool runtime,
                                 struct s5400_report *out)
{
    if (!valid(rc) || !out || !rc->write || !rc->delay_us)
        return S5400_INVALID;
    const struct s5400_board *b = rc->board;
    uint64_t elbi = b->elbi.base, atu = b->dbi.base + ATU0;
    uint32_t ctl, state, bus;
    if (!rc->read(rc->ctx, elbi + LTSSM_ENABLE, &state) ||
        !rc->read(rc->ctx, atu + 4, &ctl) ||
        !rc->read(rc->ctx, b->dbi.base + 0x18, &bus))
        return S5400_IO_ERROR;
    if (state || (ctl & ENABLE))
        return S5400_BUSY;
    if ((bus & 0xffff) != 0x100 || !(bus & 0xff0000))
        return S5400_BAD_CONFIG;

    struct s5400_rc copy = *rc;
    struct s5400_host h = host(&copy);
    uint8_t cap;
    enum s5400_result status = s5400_root_cap(&h, &cap);
    if (status != S5400_OK)
        return status;
    if (cap > 0xcc)
        return S5400_BAD_CONFIG;
    if (!rc->read(rc->ctx, b->dbi.base + cap, &ctl))
        return S5400_IO_ERROR;
    if (ctl == UINT32_MAX || ((ctl >> 16) & 15) < 2)
        return S5400_BAD_CONFIG;

    rc->delay_us(rc->ctx, b->perst_delay_us);
    /* Link Status 2 occupies the upper half of the target-speed word.
     * Never echo write-one-to-clear status bits back to the controller. */
    if (!rc->write(rc->ctx, elbi + XFER_PENDING, 1) ||
        !update(rc, cap + 0x30u, 0xffff000fu, runtime ? 3u : 1u) ||
        !update(rc, 0x710, 0x3fu << 16, (runtime ? 3u : 1u) << 16) ||
        !update(rc, 0x80c, 0x1fu << 8, (runtime ? 2u : 1u) << 8) ||
        !rc->write(rc->ctx, elbi + LTSSM_ENABLE, 1))
        return S5400_IO_ERROR;
    for (unsigned i = 0; i < 4800; ++i) {
        status = link(rc);
        if (status == S5400_OK)
            break;
        if (status != S5400_LINK_DOWN)
            return status;
        rc->delay_us(rc->ctx, 10);
    }
    if (status != S5400_OK)
        return S5400_TIMEOUT;

    uint64_t base = b->config.base;
    if (!rc->write(rc->ctx, atu + 8, (uint32_t)base) ||
        !rc->write(rc->ctx, atu + 12, (uint32_t)(base >> 32)) ||
        !rc->write(rc->ctx, atu + 16, (uint32_t)(base + b->config.size - 1)) ||
        !rc->write(rc->ctx, atu + 20, BUS1) ||
        !rc->write(rc->ctx, atu + 24, 0) ||
        !rc->write(rc->ctx, atu, CFG0) ||
        !rc->write(rc->ctx, atu + 4, ENABLE))
        return S5400_IO_ERROR;
    for (unsigned i = 0; i < 100; ++i) {
        if (!rc->read(rc->ctx, atu + 4, &ctl))
            return S5400_IO_ERROR;
        if (ctl & ENABLE) {
            if (!rc->write(rc->ctx, elbi + XFER_PENDING, 0))
                return S5400_IO_ERROR;
            return s5400_rc_inspect(rc, out);
        }
        rc->delay_us(rc->ctx, 10);
    }
    return S5400_TIMEOUT;
}
