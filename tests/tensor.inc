/* Fixed independent expectations for the two production Tensor G4 boards. */
struct tensor_fixture {
    struct pixel_fixture pixel;
    uint32_t pmu, share, events;
    unsigned binds, drains, delivered;
    bool wrong_mux, fail_pmu, fail_restore, fail_bind, fail_drain;
    s5400_tensor_irq handler;
    void *argument;
};

static const uint32_t bank_reg[] = {
    0x10840180, 0x10840180, 0x10840220, 0x10840220, 0x10840220,
    0x10c40040, 0x10840220, 0x10840100, 0x154e0000, 0x12040000
};
static const unsigned pin_bit[] = {2, 3, 0, 2, 1, 6, 3, 3, 1, 0};

static bool soc_access(struct tensor_fixture *f)
{
    return ++f->pixel.boot.accesses != f->pixel.boot.fail_at;
}

static bool soc_read(void *ctx, uint64_t a, uint32_t *v)
{
    struct tensor_fixture *f = (struct tensor_fixture *)ctx;
    if (a == 0x12020704) {
        *v = f->share;
        return soc_access(f);
    }
    uint32_t data = 0x80, con = 0;
    bool found = false;
    for (unsigned i = 0; i < 10; ++i) {
        if (a != bank_reg[i] && a != bank_reg[i] + 4)
            continue;
        found = true;
        if (i != 8 && !f->wrong_mux)
            con |= 1u << (pin_bit[i] * 4);
        if (i == 8 || f->pixel.pins[i])
            data |= 1u << pin_bit[i];
    }
    if (found) {
        *v = (a & 4) ? data : con;
        return soc_access(f);
    }
    return pixel_read(ctx, a, v);
}

static bool soc_write(void *ctx, uint64_t a, uint32_t v)
{
    struct tensor_fixture *f = (struct tensor_fixture *)ctx;
    if (a == 0x12020704) {
        if (!soc_access(f))
            return false;
        f->share = v;
        return true;
    }
    if (a == 0x12400830) {
        if (!soc_access(f))
            return false;
        assert(v && !(v & ~0x30u));
        f->pixel.boot.dbi[0x830/4] &= ~v;
        return true;
    }
    unsigned changed = 0;
    for (unsigned i = 0; i < 10; ++i) {
        if (a != bank_reg[i] + 4)
            continue;
        assert(i != 8 && (v & 0x80) && f->pixel.mapped == 6 && !f->wrong_mux);
        bool high = (v & (1u << pin_bit[i])) != 0;
        if (high != f->pixel.pins[i]) {
            if (!soc_access(f))
                return false;
            assert(!changed);
            ++changed;
            f->pixel.pins[i] = high;
        }
    }
    if (changed)
        return true;
    return pixel_write(ctx, a, v);
}

static bool soc_pmu(void *ctx, uint64_t addr, uint32_t mask, uint32_t value, uint32_t *old)
{
    struct tensor_fixture *f = (struct tensor_fixture *)ctx;
    assert(addr == 0x15463ec4 && (mask == 1 || mask == 0x400 || mask == 0x401));
    assert(!(value & ~mask));
    if (f->fail_pmu || (mask == 0x401 && f->fail_restore))
        return false;
    *old = f->pmu;
    f->pmu = (*old & ~mask) | value;
    return true;
}

static bool soc_bind(void *ctx, uint32_t spi, s5400_tensor_irq handler, void *arg)
{
    struct tensor_fixture *f = (struct tensor_fixture *)ctx;
    assert(spi == 416 && handler && arg && !f->handler && f->pmu == 0x481 && f->share == 0x83);
    assert(f->pixel.boot.dbi[0x8e8/4] == 0x10101010);
    assert(f->pixel.boot.dbi[0x82c/4] == UINT32_MAX && !f->pixel.boot.dbi[0x828/4]);
    if (f->fail_bind)
        return false;
    ++f->binds;
    f->handler = handler;
    f->argument = arg;
    return true;
}

static bool soc_drain(void *ctx, uint32_t spi)
{
    struct tensor_fixture *f = (struct tensor_fixture *)ctx;
    assert(spi == 416 && f->handler && f->pixel.boot.dbi[0x82c/4] == UINT32_MAX);
    assert(!f->pixel.boot.dbi[0x828/4]);
    if (f->fail_drain)
        return false;
    f->handler = NULL;
    ++f->drains;
    return true;
}

static void soc_event(void *ctx, uint32_t events)
{
    struct tensor_fixture *f = (struct tensor_fixture *)ctx;
    assert(f->handler && f->pixel.boot.dbi[0x830/4] == 0x100);
    ++f->delivered;
    f->events |= events;
}

static enum s5400_result soc_poll(void *ctx, enum s5400_phase phase)
{
    struct tensor_fixture *f = (struct tensor_fixture *)ctx;
    uint32_t *dbi = f->pixel.boot.dbi;
    assert(f->handler && f->binds == 2 && f->drains == 1 && phase == S5400_IPC_INIT);
    assert(dbi[0x820/4] == 0xf6200000 && !dbi[0x824/4]);
    assert(dbi[0x828/4] == 0x30 && dbi[0x82c/4] == ~0x30u);
    assert(f->pixel.boot.elbi[0x18/4] == 0x400 && dbi[0x830/4] == 0x100);
    assert(f->handler(f->argument, 414) == S5400_INVALID);
    dbi[0x830/4] |= 0x30;
    uint32_t irq = f->pixel.boot.host.services ? 448u : 416u;
    if (irq == 448)
        assert(f->handler(f->argument, 416) == S5400_INVALID);
    enum s5400_result status = f->handler(f->argument, irq);
    if (status != S5400_OK)
        return status;
    assert(f->events == 3 && f->delivered == 1);
    return boot_poll(ctx, phase);
}

static void soc_reset(struct tensor_fixture *f, const struct s5400_board *b)
{
    memset(f, 0, sizeof *f);
    reset_fixture(&f->pixel, b);
    f->pmu = 0x80;
    f->share = 0x81;
    f->pixel.boot.elbi[0x18/4] = 0x20400;
    f->pixel.boot.dbi[0x830/4] = 0x130;
}

static void tensor_test(const struct s5400_board *b)
{
    struct tensor_fixture f;
    struct s5400_tensor_ops services = {soc_pmu, soc_bind, soc_drain, soc_event, 4};
    struct s5400_pixel_ops ops = pixel_ops(b, &f.pixel);
    ops.rc.ctx = &f;
    ops.rc.read = soc_read;
    ops.rc.write = soc_write;
    ops.sample = NULL;
    ops.drive = NULL;
    ops.reset = S5400_RESET_NORMAL;
    ops.tensor = &services;
    ops.poll = soc_poll;
    struct s5400_pixel s;
    memset(&s, 0, sizeof s);
    struct s5400_boot_report r;
    soc_reset(&f, b);
    services.first_vector = 31;
    assert(s5400_xnu_pixel_start(&s, &ops, &r) == S5400_INVALID && !f.pixel.verified);
    services.first_vector = 4;
    assert(s5400_xnu_pixel_start(&s, &ops, &r) == S5400_OK);
    unsigned accesses = f.pixel.boot.accesses;
    assert(f.handler(f.argument, 416) == S5400_MORE && f.delivered == 1);
    f.fail_drain = true;
    assert(!s5400_pixel_stop(&s) && f.pixel.mapped == 6 && !f.pixel.quiet);
    f.fail_drain = false;
    f.fail_restore = true;
    assert(!s5400_pixel_stop(&s) && s.owned && !f.pixel.releases && f.drains == 2);
    f.fail_restore = false;
    assert(s5400_pixel_stop(&s) && f.pmu == 0x80 && f.share == 0x81 && !f.handler);
    for (unsigned i = 1; i <= accesses; ++i) {
        soc_reset(&f, b);
        f.pixel.boot.fail_at = i;
        assert(s5400_xnu_pixel_start(&s, &ops, &r) != S5400_OK);
        if (r.cleanup_failed)
            assert(s5400_pixel_stop(&s));
        assert(!s.owned && !f.handler && !f.pixel.mapped && f.binds == f.drains);
        assert(f.pmu == 0x80 && f.share == 0x81 && f.pixel.releases == 1);
    }
    soc_reset(&f, b);
    f.fail_pmu = true;
    assert(s5400_xnu_pixel_start(&s, &ops, &r) == S5400_IO_ERROR && !f.pixel.mapped);
    soc_reset(&f, b);
    f.wrong_mux = true;
    assert(s5400_xnu_pixel_start(&s, &ops, &r) == S5400_IO_ERROR && !f.pixel.boot.links);
    soc_reset(&f, b);
    f.fail_bind = true;
    assert(s5400_xnu_pixel_start(&s, &ops, &r) == S5400_IO_ERROR && !f.binds && !s.owned);
    soc_reset(&f, b);
    f.pixel.boot.dbi[0x828/4] = 1;
    assert(s5400_xnu_pixel_start(&s, &ops, &r) == S5400_IO_ERROR && !f.binds);
    assert(f.pixel.boot.dbi[0x828/4] == 1 && !f.pixel.boot.rings);
    printf("%s: Tensor power, GPIO, MSI and %u injected I/O faults passed\n", b->name, accesses);
}
