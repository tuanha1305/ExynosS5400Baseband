#include "rc_internal.h"

/* Shared MSI page offsets for the S5400 two-image ROM protocol. */
#define ERROR_REPORT 0x08u
#define STAGE 0x10u
#define IMAGE_LOW 0x14u
#define IMAGE_HIGH 0x18u
#define IMAGE_SIZE 0x1cu
#define BL1_COMPLETE 0x3fffu
#define LOADER_COMPLETE 0xffffu

static enum s5400_result connect_cp(const struct s5400_boot_ops *ops,
                                      struct s5400_boot_report *log, bool runtime)
{
    const struct s5400_rc *rc = &ops->rc;
    struct s5400_report *result = runtime ? &log->runtime : &log->rom;
    log->phase = runtime ? S5400_RUNTIME_LINK : S5400_ROM_LINK;
    if (!ops->prepare_link(rc->ctx, runtime))
        return S5400_IO_ERROR;
    enum s5400_result status = s5400_rc_train(rc, runtime, result);
    if (status != S5400_OK)
        return status;
    if (result->device != ops->expected_device)
        return S5400_UNEXPECTED_ENDPOINT;
    if (!runtime && (result->speed != 1 || result->width != 1))
        return S5400_BAD_CONFIG;
    return ops->attach(rc->ctx, runtime) ? S5400_OK : S5400_IO_ERROR;
}

static enum s5400_result image(const struct s5400_boot_ops *ops,
                                struct s5400_boot_report *log, bool first)
{
    const struct s5400_rc *rc = &ops->rc;
    const struct s5400_board *b = rc->board;
    uint64_t addr = b->ipc.base + b->boot_offset, msi = b->msi.base;
    uint32_t bytes = first ? ops->bl1_size : ops->loader_size;
    uint32_t done = first ? BL1_COMPLETE : LOADER_COMPLETE;
    log->phase = first ? S5400_BL1 : S5400_LOADER;
    if (!ops->stage_signed(rc->ctx, log->phase, addr, bytes))
        return S5400_BOOT_ERROR;
    /* Reject stale completion before handing the current image to the ROM. */
    if (!rc->read(rc->ctx, msi + STAGE, &log->stage))
        return S5400_IO_ERROR;
    if (log->stage == UINT32_MAX || log->stage >= done ||
        (!first && log->stage != BL1_COMPLETE))
        return S5400_BOOT_ERROR;
    if (!rc->write(rc->ctx, msi + IMAGE_LOW, (uint32_t)addr) ||
        !rc->write(rc->ctx, msi + IMAGE_HIGH, (uint32_t)(addr >> 32)) ||
        !rc->write(rc->ctx, msi + IMAGE_SIZE, bytes) ||
        !ops->doorbell(rc->ctx, b->doorbell))
        return S5400_IO_ERROR;
    for (unsigned i = 0; i < 200; ++i) {
        rc->delay_us(rc->ctx, 20000);
        if (!rc->read(rc->ctx, msi + STAGE, &log->stage) ||
            !rc->read(rc->ctx, msi + ERROR_REPORT, &log->error))
            return S5400_IO_ERROR;
        if (log->error || log->stage > done)
            return S5400_BOOT_ERROR;
        if (log->stage == done)
            return S5400_OK;
    }
    return S5400_TIMEOUT;
}

static enum s5400_result wait_event(const struct s5400_boot_ops *ops,
                                     struct s5400_boot_report *log, enum s5400_phase event)
{
    log->phase = event;
    unsigned limit = event == S5400_WAKE ? 200u : 750u;
    for (unsigned i = 0; i < limit; ++i) {
        enum s5400_result status = ops->poll(ops->rc.ctx, event);
        if (status != S5400_MORE)
            return status;
        ops->rc.delay_us(ops->rc.ctx, 20000);
    }
    return S5400_TIMEOUT;
}

static enum s5400_result init_ipc(const struct s5400_boot_ops *ops)
{
    const struct s5400_rc *rc = &ops->rc;
    uint64_t ipc = rc->board->ipc.base;
    uint32_t command, magic, access;
    if (!rc->read(rc->ctx, ipc + 0x804, &command))
        return S5400_IO_ERROR;
    if (command != 0xc8) /* valid interrupt, valid command, PHONE_START */
        return S5400_BOOT_ERROR;

    /* A fresh PHONE_START grants ownership of both legacy queues. Never
     * clear IPC buffers while waiting for an IRQ or when resuming a link. */
    if (!rc->write(rc->ctx, ipc, 0) || !rc->write(rc->ctx, ipc + 4, 0))
        return S5400_IO_ERROR;
    for (unsigned i = 0; i < 8; ++i)
        if (!rc->write(rc->ctx, ipc + rc->board->fmt_indices + 4u * i, 0))
            return S5400_IO_ERROR;
    if (!rc->write(rc->ctx, ipc, 0xaa) || !rc->write(rc->ctx, ipc + 4, 1) ||
        !rc->read(rc->ctx, ipc, &magic) || !rc->read(rc->ctx, ipc + 4, &access))
        return S5400_IO_ERROR;
    if (magic != 0xaa || access != 1)
        return S5400_NOT_READY;
    if (!rc->write(rc->ctx, ipc + 0x800, 0xc2) || /* INIT_END */
        !ops->doorbell(rc->ctx, rc->board->doorbell))
        return S5400_IO_ERROR;
    return S5400_OK;
}

static enum s5400_result start(const struct s5400_boot_ops *ops, struct s5400_boot_report *log)
{
    const struct s5400_rc *rc = &ops->rc;
    uint64_t msi = rc->board->msi.base;
    log->phase = S5400_POWER;
    if (!rc->write(rc->ctx, msi + STAGE, 0) ||
        !rc->write(rc->ctx, msi + 0x34, 0) ||
        !rc->read(rc->ctx, msi + STAGE, &log->stage) || log->stage ||
        !ops->power_on(rc->ctx))
        return S5400_IO_ERROR;
    rc->delay_us(rc->ctx, 200000);
    enum s5400_result status = connect_cp(ops, log, false);
    if (status != S5400_OK)
        return status;
    status = image(ops, log, true);
    if (status != S5400_OK)
        return status;
    rc->delay_us(rc->ctx, 10000);
    status = image(ops, log, false);
    if (status != S5400_OK)
        return status;
    rc->delay_us(rc->ctx, 10000);
    uint32_t stage;
    if (!rc->write(rc->ctx, msi + STAGE, 0) ||
        !rc->read(rc->ctx, msi + STAGE, &stage) || stage ||
        !ops->power_down_link(rc->ctx))
        return S5400_IO_ERROR;
    status = wait_event(ops, log, S5400_WAKE);
    if (status != S5400_OK)
        return status;
    status = connect_cp(ops, log, true);
    if (status != S5400_OK)
        return status;
    status = wait_event(ops, log, S5400_IPC_INIT);
    if (status != S5400_OK)
        return status;
    status = init_ipc(ops);
    if (status != S5400_OK)
        return status;
    log->phase = S5400_ONLINE;
    return S5400_OK;
}

enum s5400_result s5400_boot(const struct s5400_boot_ops *ops, struct s5400_boot_report *out)
{
    if (!out)
        return S5400_INVALID;
    *out = (struct s5400_boot_report){0};
    if (!ops || !ops->rc.board || !ops->rc.read || !ops->rc.write || !ops->rc.delay_us ||
        !ops->acquire || !ops->power_on || !ops->prepare_link || !ops->attach ||
        !ops->stage_signed || !ops->doorbell || !ops->power_down_link ||
        !ops->poll || !ops->shutdown || !ops->expected_device ||
        ops->expected_device == UINT16_MAX)
        return S5400_INVALID;
    const struct s5400_board *b = ops->rc.board;
    if (s5400_board_lookup(b->overlay_id, b->revision) != b)
        return S5400_BOARD_MISMATCH;
    if (!ops->bl1_size || !ops->loader_size ||
        ops->bl1_size > b->ipc.size - b->boot_offset ||
        ops->loader_size > b->ipc.size - b->boot_offset)
        return S5400_INVALID;
    if (!ops->acquire(ops->rc.ctx))
        return S5400_BUSY;
    enum s5400_result status = start(ops, out);
    if (status != S5400_OK)
        out->cleanup_failed = !ops->shutdown(ops->rc.ctx);
    return status;
}
