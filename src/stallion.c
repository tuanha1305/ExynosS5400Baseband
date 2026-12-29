#include "S5400Stallion.h"
#include "tensor_internal.h"
#include "xnu_internal.h"

#define SPI_BASE 32u
#define PAGE_BYTES 4096u

static enum s5400_result interrupt(void *arg, uint32_t intid)
{
    struct s5400_stallion *h = arg;
    uint32_t spi = h->ops.rc.board->pixel.msi_spi;
    if (intid != SPI_BASE + spi || !h->handler)
        return S5400_INVALID;
    return h->handler(h->argument, spi);
}

static bool bind_irq(void *ctx, uint32_t spi, s5400_tensor_irq handler, void *arg)
{
    struct s5400_stallion *h = ctx;
    if (h->handler || spi != h->ops.rc.board->pixel.msi_spi)
        return false;
    h->handler = handler;
    h->argument = arg;
    if (h->services->bind_level_high(h, SPI_BASE + spi, interrupt, h))
        return true;
    h->handler = NULL;
    h->argument = NULL;
    return false;
}

static bool drain_irq(void *ctx, uint32_t spi)
{
    struct s5400_stallion *h = ctx;
    if (spi != h->ops.rc.board->pixel.msi_spi ||
        !h->services->unbind_sync(h, SPI_BASE + spi))
        return false;
    h->handler = NULL;
    h->argument = NULL;
    return true;
}

/* Retain the exact live prefix across failed invalidations. The Pixel layer
 * tracks only complete windows, so an interrupted map must be drained first. */
static bool remove_prefix(struct s5400_stallion *h)
{
    while (h->bytes) {
        uint32_t offset = h->bytes - PAGE_BYTES;
        if (!h->services->hsi1_page(h, h->partial->base + offset, false))
            return false;
        h->bytes = offset;
    }
    h->partial = NULL;
    return true;
}

static bool quiesce(void *ctx)
{
    struct s5400_stallion *h = ctx;
    if (!h->drained && !h->services->quiesce(h))
        return false;
    h->drained = true;
    return remove_prefix(h);
}

static bool identity(void *ctx, uint8_t hsi, const struct s5400_window *w, bool map)
{
    struct s5400_stallion *h = ctx;
    unsigned n = h->session.mapped;
    if (!h->session.owned || hsi != 1 || !w || !w->size ||
        ((w->base | w->size) & (PAGE_BYTES - 1)) || (!map && !n) ||
        w != s5400_pixel_region(h->ops.rc.board, map ? n : n - 1))
        return false;
    if (!map) {
        if (!h->drained || (h->partial && h->partial != w))
            return false;
        if (!h->partial) {
            h->partial = w;
            h->bytes = w->size;
        }
        return remove_prefix(h);
    }
    if (h->drained || h->partial)
        return false;
    h->partial = w;
    while (h->bytes < w->size) {
        if (!h->services->hsi1_page(h, w->base + h->bytes, true))
            return false;
        h->bytes += PAGE_BYTES;
    }
    h->bytes = 0;
    h->partial = NULL;
    return true;
}

enum s5400_result s5400_stallion_start(struct s5400_stallion *h,
                                       const struct s5400_stallion_services *services,
                                       struct s5400_boot_report *out)
{
    if (!out)
        return S5400_INVALID;
    *out = (struct s5400_boot_report){0};
    if (!h || !services)
        return S5400_INVALID;
    if (h->session.owned || h->handler || h->partial || h->bytes)
        return S5400_BUSY;
    const struct s5400_board *b = h->ops.rc.board;
    if (!b || b != s5400_board_lookup(0x61306, 0x10000) ||
        b->pixel.hsi != 1 || b->pixel.msi_spi != 416)
        return S5400_BOARD_MISMATCH;
    enum s5400_result status = s5400_xnu_admit(b);
    if (status != S5400_OK)
        return status;
    if (!s5400_stallion_platform(b))
        return S5400_BOARD_MISMATCH;
    if (!services->pmu_update || !services->bind_level_high || !services->unbind_sync ||
        !services->notify || !services->hsi1_page || !services->quiesce)
        return S5400_INVALID;
    h->drained = false;
    h->services = services;
    h->tensor = (struct s5400_tensor_ops){
        services->pmu_update, bind_irq, drain_irq, services->notify, services->first_vector
    };
    h->ops.rc.ctx = h;
    h->ops.tensor = &h->tensor;
    h->ops.identity = identity;
    h->ops.quiesce = quiesce;
    return s5400_pixel_start(&h->session, &h->ops, out);
}
