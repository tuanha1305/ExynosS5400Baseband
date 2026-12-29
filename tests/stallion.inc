/* Independent page ledger and absolute INTID service for the board worker. */
struct stallion_fixture {
    struct tensor_fixture soc;
    unsigned pages, fail_add, fail_remove;
};

static bool gic_bind(void *ctx, uint32_t intid, s5400_tensor_irq handler, void *arg)
{
    assert(intid == 448 && arg == ctx);
    return soc_bind(ctx, 416, handler, arg);
}

static bool gic_drain(void *ctx, uint32_t intid)
{
    assert(intid == 448);
    return soc_drain(ctx, 416);
}

static bool hsi_page(void *ctx, uint64_t addr, bool map)
{
    struct stallion_fixture *f = (struct stallion_fixture *)ctx;
    static const uint32_t bases[] = {
        0xea400000, 0xf6200000, 0xe8000000, 0xe9c00000, 0xeac00000, 0x197fd000
    };
    static const unsigned counts[] = {2048, 1, 256, 1024, 1024, 3};
    assert(map ? !f->soc.pixel.quiet : f->soc.pixel.quiet && f->pages && !f->soc.handler);
    unsigned n = map ? f->pages + 1 : f->pages;
    unsigned pos = n - 1, i = 0;
    while (i < 6 && pos >= counts[i])
        pos -= counts[i++];
    assert(i < 6 && addr == bases[i] + 4096u * pos);
    if (n == (map ? f->fail_add : f->fail_remove))
        return false;
    f->pages = map ? n : n - 1;
    f->soc.pixel.mapped = f->pages == 4356 ? 6u : 0u;
    return true;
}

static const struct s5400_stallion_services board_services = {
    soc_pmu, gic_bind, gic_drain, soc_event, hsi_page, quiesce, 4
};

static struct s5400_stallion *stallion_reset(struct stallion_fixture *f, const struct s5400_board *b)
{
    memset(f, 0, sizeof *f);
    soc_reset(&f->soc, b);
    struct s5400_stallion *h = &f->soc.pixel.boot.host;
    h->ops = pixel_ops(b, &f->soc.pixel);
    h->ops.reset = S5400_RESET_NORMAL;
    h->ops.rc.read = soc_read;
    h->ops.rc.write = soc_write;
    h->ops.sample = NULL;
    h->ops.drive = NULL;
    h->ops.poll = soc_poll;
    return h;
}

static void stallion_reject(const struct s5400_board *b)
{
    struct stallion_fixture f;
    struct s5400_stallion *h = stallion_reset(&f, b);
    struct s5400_boot_report r;
    assert(s5400_stallion_start(h, &board_services, &r) == S5400_BOARD_MISMATCH);
    assert(!f.soc.pixel.boot.accesses && !f.soc.pixel.verified);
}

static void stallion_test(const struct s5400_board *b, bool managed)
{
    if (b->overlay_id != 0x61306) {
        stallion_reject(b);
        return;
    }
    struct stallion_fixture f;
    struct s5400_stallion *h = stallion_reset(&f, b);
    struct s5400_boot_report r;
    if (!managed) {
        assert(s5400_stallion_start(h, &board_services, &r) == S5400_DISABLED);
        assert(!f.soc.pixel.boot.accesses && !f.soc.pixel.verified && !f.pages);
        return;
    }
    struct s5400_stallion_services bad = board_services;
    bad.hsi1_page = NULL;
    assert(s5400_stallion_start(h, &bad, &r) == S5400_INVALID && !f.soc.pixel.verified);
    assert(s5400_stallion_start(h, &board_services, &r) == S5400_OK);
    assert(f.pages == 4356 && f.soc.events == 3 && r.phase == S5400_ONLINE);
    assert(s5400_stallion_start(h, &board_services, &r) == S5400_BUSY);
    assert(!h->ops.identity(h, 1, &b->ipc, true) && !h->ops.identity(h, 1, &b->pixel.voice, false));
    f.soc.fail_drain = true;
    assert(!s5400_pixel_stop(&h->session) && !f.soc.pixel.quiet && f.pages == 4356);
    f.soc.fail_drain = false;
    f.fail_remove = 4000;
    assert(!s5400_pixel_stop(&h->session) && f.pages == 4000 && h->session.owned);
    f.fail_remove = 0;
    assert(s5400_pixel_stop(&h->session) && !f.pages && f.soc.pixel.quiet == 1);
    assert(f.soc.pixel.releases == 1 && f.soc.pmu == 0x80 && !h->handler);

    const unsigned faults[] = {1, 2048, 2049, 2050, 2200, 2306, 3300, 3330, 4354, 4356};
    for (unsigned i = 0; i < sizeof faults / sizeof faults[0]; ++i) {
        h = stallion_reset(&f, b);
        f.fail_add = faults[i];
        f.fail_remove = faults[i] - 1;
        assert(s5400_stallion_start(h, &board_services, &r) == S5400_IO_ERROR);
        assert(!f.soc.binds && !f.soc.pixel.boot.rings && f.pages == f.fail_remove);
        if (f.pages) {
            assert(r.cleanup_failed && h->session.owned && !f.soc.pixel.releases);
            f.fail_remove = 0;
            assert(s5400_pixel_stop(&h->session));
        }
        assert(!h->session.owned && !f.pages && !h->partial && !h->bytes);
        assert(f.soc.pixel.quiet == 1 && f.soc.pixel.releases == 1 && f.soc.pmu == 0x80);
    }
    puts("stallion: GIC dispatch, 4356 isolated DMA pages and partial rollback passed");
}
