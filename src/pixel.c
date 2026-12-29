#include "phy_internal.h"
#include "rc_internal.h"
#include "tensor_internal.h"

static bool read32(void *ctx, uint64_t a, uint32_t *v)
{
    const struct s5400_rc *rc = &((struct s5400_pixel *)ctx)->ops->rc;
    return rc->read(rc->ctx, a, v);
}

static bool write32(void *ctx, uint64_t a, uint32_t v)
{
    const struct s5400_rc *rc = &((struct s5400_pixel *)ctx)->ops->rc;
    return rc->write(rc->ctx, a, v);
}

static void sleep_us(void *ctx, uint32_t us)
{
    const struct s5400_rc *rc = &((struct s5400_pixel *)ctx)->ops->rc;
    rc->delay_us(rc->ctx, us);
}

static bool acquire(void *ctx)
{
    struct s5400_pixel *s = ctx;
    s->owned = s->ops->acquire(s->ops->rc.ctx);
    return s->owned;
}

const struct s5400_window *s5400_pixel_region(const struct s5400_board *b, unsigned index)
{
    switch (index) {
    case 0: return &b->ipc;
    case 1: return &b->msi;
    case 2: return &b->pixel.downlink_control;
    case 3: return &b->pixel.uplink;
    case 4: return &b->pixel.gnss;
    case 5: return &b->pixel.voice;
    default: return NULL;
    }
}

bool s5400_pixel_stop(struct s5400_pixel *s)
{
    if (!s)
        return false;
    if (!s->owned)
        return true;
    const struct s5400_pixel_ops *ops = s->ops;
    const struct s5400_board *b = ops->rc.board;
    void *ctx = ops->rc.ctx;
    if (!s5400_tensor_disarm(s) || (!s->quiet && !ops->quiesce(ctx)))
        return false;
    s->quiet = true;
    while (s->mapped) {
        if (!ops->identity(ctx, b->pixel.hsi, s5400_pixel_region(b, s->mapped - 1), false))
            return false;
        --s->mapped;
    }
    if (!s5400_tensor_restore(s) || !ops->release(ctx))
        return false;
    s->owned = false;
    return true;
}

static bool shutdown_cp(void *ctx)
{
    return s5400_pixel_stop(ctx);
}

static bool level(const struct s5400_pixel_ops *ops, const struct s5400_pin *pin,
                  bool high, uint32_t delay_ms)
{
    void *ctx = ops->rc.ctx;
    bool old;
    if (!s5400_tensor_sample(ops, pin, &old))
        return false;
    if (old == high)
        return true;
    if (!s5400_tensor_drive(ops, pin, high))
        return false;
    if (delay_ms)
        ops->rc.delay_us(ctx, delay_ms * 1000u);
    return true;
}

static bool power(void *ctx)
{
    struct s5400_pixel *s = ctx;
    const struct s5400_pixel_ops *ops = s->ops;
    const struct s5400_board *b = ops->rc.board;
    const struct s5400_pixel_profile *p = &b->pixel;
    if (!ops->supplies_ready(ops->rc.ctx, p->pmic_usid, p->clock_usid) || !s5400_tensor_power(s))
        return false;
    const struct s5400_window *w;
    while ((w = s5400_pixel_region(b, s->mapped)) != NULL) {
        if (!ops->identity(ops->rc.ctx, p->hsi, w, true))
            return false;
        ++s->mapped;
    }
    if (!level(ops, &p->perst_n, false, 0) || !level(ops, &p->active, true, 0) ||
        !level(ops, &p->dump, false, 0) || !level(ops, &p->partial_n, true, 0) ||
        !write32(s, b->ipc.base + 0x800, 0) || !write32(s, b->ipc.base + 0x804, 0))
        return false;
    if (ops->reset == S5400_RESET_WA) {
        if (!level(ops, &p->reset_n, false, 50) || !level(ops, &p->power, false, 0))
            return false;
        sleep_us(s, 50);
        return level(ops, &p->power, true, 50) && level(ops, &p->reset_n, true, 50);
    }
    return level(ops, &p->wake, true, 10) && level(ops, &p->wake, false, 0) &&
           level(ops, &p->reset_n, false, 0) && level(ops, &p->cp_wrst_n, false, 0) &&
           level(ops, &p->power, false, 30) && level(ops, &p->pm_wrst_n, false, 50) &&
           level(ops, &p->pm_wrst_n, true, 10) && level(ops, &p->power, true, 10) &&
           level(ops, &p->reset_n, true, 10) && level(ops, &p->cp_wrst_n, true, 0);
}

static bool prepare(void *ctx, bool runtime)
{
    struct s5400_pixel *s = ctx;
    const struct s5400_pixel_ops *ops = s->ops;
    const struct s5400_pin *perst = &ops->rc.board->pixel.perst_n;
    if (!level(ops, perst, false, 0))
        return false;
    s->phy_status = s5400_pixel_phy(s, runtime);
    return s->phy_status == S5400_OK && level(ops, perst, true, 0);
}

static bool attach(void *ctx, bool runtime)
{
    struct s5400_pixel *s = ctx;
    const struct s5400_pixel_ops *ops = s->ops;
    s->bar0 = (struct s5400_window){0};
    return s5400_tensor_arm(s) && ops->attach(ops->rc.ctx, runtime, &s->bar0) &&
           s5400_rc_bar_ready(&ops->rc, ops->expected_device, &s->bar0);
}

static bool stage(void *ctx, enum s5400_phase phase, uint64_t addr, uint32_t bytes)
{
    const struct s5400_pixel_ops *ops = ((struct s5400_pixel *)ctx)->ops;
    const struct s5400_board *b = ops->rc.board;
    const struct s5400_image *image = phase == S5400_BL1 ? &ops->bl1 : &ops->loader;
    return (phase == S5400_BL1 || phase == S5400_LOADER) && bytes == image->size &&
           addr == b->ipc.base + b->boot_offset && bytes <= b->ipc.size - b->boot_offset &&
           ops->publish(ops->rc.ctx, addr, image);
}

static bool ring(void *ctx, uint32_t mask)
{
    struct s5400_pixel *s = ctx;
    const struct s5400_pixel_ops *ops = s->ops;
    const struct s5400_rc *rc = &ops->rc;
    uint32_t posted;
    /* A failed flush leaves delivery uncertain. Never repeat a notification. */
    return mask == rc->board->doorbell && ops->sync_for_device(rc->ctx) &&
           s5400_rc_bar_ready(rc, ops->expected_device, &s->bar0) &&
           rc->write(rc->ctx, s->bar0.base, mask) &&
           rc->read(rc->ctx, s->bar0.base, &posted) && posted != UINT32_MAX;
}

static bool down(void *ctx)
{
    const struct s5400_pixel_ops *ops = ((struct s5400_pixel *)ctx)->ops;
    return s5400_tensor_disarm(ctx) && ops->link_off(ops->rc.ctx);
}

static enum s5400_result poll(void *ctx, enum s5400_phase event)
{
    const struct s5400_pixel_ops *ops = ((struct s5400_pixel *)ctx)->ops;
    if (event == S5400_WAKE) {
        bool awake;
        if (!s5400_tensor_sample(ops, &ops->rc.board->pixel.cp_wake, &awake))
            return S5400_IO_ERROR;
        return awake ? S5400_OK : S5400_MORE;
    }
    return ops->poll(ops->rc.ctx, event);
}

enum s5400_result s5400_pixel_start(struct s5400_pixel *s, const struct s5400_pixel_ops *ops,
                                     struct s5400_boot_report *out)
{
    if (!out)
        return S5400_INVALID;
    *out = (struct s5400_boot_report){0};
    if (!s || !ops || !ops->rc.board || !ops->rc.read || !ops->rc.write || !ops->rc.delay_us ||
        !ops->expected_device || ops->expected_device == UINT16_MAX ||
        (ops->reset != S5400_RESET_NORMAL && ops->reset != S5400_RESET_WA) ||
        !ops->bl1.data || !ops->loader.data || !ops->verify || !ops->publish ||
        !ops->acquire || !ops->supplies_ready || !s5400_tensor_valid(ops) ||
        !ops->identity || !ops->enable || !ops->tune || !ops->host_ready ||
        !ops->attach || !ops->sync_for_device || !ops->link_off || !ops->poll ||
        !ops->quiesce || !ops->release)
        return S5400_INVALID;
    if (s->owned)
        return S5400_BUSY;
    const struct s5400_board *b = ops->rc.board;
    if (s5400_board_lookup(b->overlay_id, b->revision) != b)
        return S5400_BOARD_MISMATCH;
    uint32_t capacity = b->ipc.size - b->boot_offset;
    if (!ops->bl1.size || ops->bl1.size > capacity || !ops->loader.size || ops->loader.size > capacity)
        return S5400_INVALID;
    if (!ops->verify(ops->rc.ctx, S5400_BL1, &ops->bl1) ||
        !ops->verify(ops->rc.ctx, S5400_LOADER, &ops->loader))
        return S5400_BOOT_ERROR;

    *s = (struct s5400_pixel){ .ops = ops };
    const struct s5400_boot_ops boot = {
        { b, s, read32, write32, sleep_us }, ops->expected_device, ops->bl1.size, ops->loader.size,
        acquire, power, prepare, attach, stage, ring, down, poll, shutdown_cp
    };
    enum s5400_result result = s5400_boot(&boot, out);
    return s->phy_status == S5400_TIMEOUT ? S5400_TIMEOUT : result;
}
