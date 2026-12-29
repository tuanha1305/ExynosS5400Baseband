#include "S5400Pixel.h"

struct pixel_fixture {
    struct boot_fixture boot;
    const struct s5400_pixel_profile *p;
    unsigned mapped, fail_map, fail_unmap, tunes, verified, quiet, releases;
    uint32_t soc, pll, reset[3];
    uint64_t stuck_at;
    bool pins[10], no_supply, bad_pin, bad_image, no_tune, no_quiet, no_release;
};

static const uint8_t test_bl1[4096] = {1}, test_loader[8192] = {2};

static bool verify_image(void *ctx, enum s5400_phase phase, const struct s5400_image *im)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    assert(!f->boot.accesses);
    if (phase == S5400_BL1)
        assert(im->data == test_bl1 && im->size == sizeof test_bl1);
    else
        assert(phase == S5400_LOADER && im->data == test_loader && im->size == sizeof test_loader);
    ++f->verified;
    return !(f->bad_image && phase == S5400_LOADER);
}

static bool publish_image(void *ctx, uint64_t a, const struct s5400_image *im)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    assert(f->verified == 2 && f->mapped == 6);
    return stage(ctx, im->data == test_bl1 ? S5400_BL1 : S5400_LOADER, a, im->size);
}

static bool supply(void *ctx, uint8_t power_id, uint8_t clock_id)
{
    assert(!power_id && clock_id == 5);
    return !((struct pixel_fixture *)ctx)->no_supply;
}

static unsigned pin_index(const struct s5400_pixel_profile *p, const struct s5400_pin *pin)
{
    const struct s5400_pin *list[] = {&p->power, &p->reset_n, &p->wake, &p->active, &p->dump,
        &p->partial_n, &p->cp_wrst_n, &p->pm_wrst_n, &p->cp_wake, &p->perst_n};
    for (unsigned i = 0; i < 10; ++i)
        if (list[i] == pin)
            return i;
    assert(false);
    return 0;
}

static bool sample(void *ctx, const struct s5400_pin *pin, bool *high)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    if (pin == &f->p->cp_wake) {
        assert(f->boot.rings == 2 && f->boot.links == 1);
        *high = !f->boot.no_wake && ++f->boot.wake > 1;
    } else {
        *high = f->pins[pin_index(f->p, pin)];
    }
    return true;
}

static bool drive(void *ctx, const struct s5400_pin *pin, bool high)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    unsigned i = pin_index(f->p, pin);
    assert(f->mapped == 6 && i != 8 && f->pins[i] != high);
    if (i == 9 && high)
        assert(f->tunes == f->boot.links && f->boot.dbi[0x890/4] == 0x12000);
    if (f->bad_pin && pin == &f->p->power)
        return false;
    f->pins[i] = high;
    return true;
}

static bool identity(void *ctx, uint8_t hsi, const struct s5400_window *w, bool map)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    const uint32_t bases[] = {0xea400000, 0xf6200000, 0xe8000000, 0xe9c00000, 0xeac00000, 0x197fd000};
    const uint32_t sizes[] = {0x800000, 4096, 0x100000, 0x400000, 0x400000, 0x3000};
    unsigned i = map ? f->mapped : f->mapped - 1;
    assert(i < 6 && hsi == 1 && w->base == bases[i] && w->size == sizes[i]);
    assert(map ? !f->quiet : f->quiet && !f->no_quiet);
    if ((map ? f->fail_map : f->fail_unmap) == i + 1)
        return false;
    f->mapped = map ? i + 1 : i;
    return true;
}

static bool pixel_read(void *ctx, uint64_t a, uint32_t *v)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    switch (a) {
    case 0x1213c710: *v = f->pll; break;
    case 0x1213c700: *v = 2; break;
    case 0x1213c704: *v = 8; break;
    case 0x1213c800: *v = 0x61; break;
    case 0x12114004: *v = f->soc; break;
    case 0x12141a80: *v = 1; break;
    case 0x121425c0: *v = 0x10; break;
    case 0x1214240c: *v = 0x80; break;
    default: return rc_read(ctx, a, v);
    }
    if (a == f->stuck_at)
        *v = 0;
    return ++f->boot.accesses != f->boot.fail_at;
}

static bool pixel_write(void *ctx, uint64_t a, uint32_t v)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    switch (a) {
    case 0x1213c710: f->pll = v; break;
    case 0x1213c700: assert(!v); break;
    case 0x1213c800: assert(v == 1); break;
    case 0x12114004: f->soc = v; break;
    case 0x12101400: case 0x12101404: case 0x12101408:
        f->reset[(a - 0x12101400)/4] = v;
        break;
    case 0x121003a4: assert(v == 13 || v == 15); break;
    case 0x121003d8: case 0x12101078: assert(v == 1); break;
    case 0x1214032c: assert(v == 3 || !v); break;
    case 0x1214132c: assert(!v); break;
    default: return rc_write(ctx, a, v);
    }
    assert(!f->pins[9]);
    return ++f->boot.accesses != f->boot.fail_at;
}

static bool tune(void *ctx, const struct s5400_pixel_profile *p, unsigned lanes)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    assert(f->p == p && lanes == 2 && !f->pins[9] && f->pins[0] && f->pins[1]);
    assert(f->pins[3] && f->pins[5] && !f->pins[4] && !f->pins[2]);
    assert(!f->reset[0] && !f->reset[1] && !f->reset[2] && f->soc == 0x31);
    ++f->tunes;
    return !f->no_tune;
}

static bool ready(void *ctx, bool runtime)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    assert(f->tunes == (runtime ? 2u : 1u) && f->pll == 0x301);
    return f->reset[0] && f->reset[1] && f->reset[2];
}

static bool quiesce(void *ctx)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    ++f->quiet;
    return !f->no_quiet;
}

static bool release_cp(void *ctx)
{
    struct pixel_fixture *f = (struct pixel_fixture *)ctx;
    assert(!f->mapped && f->quiet);
    ++f->releases;
    return !f->no_release;
}

static void reset_fixture(struct pixel_fixture *f, const struct s5400_board *b)
{
    memset(f, 0, sizeof *f);
    f->p = &b->pixel;
    f->soc = 5;
    f->pll = 3;
    f->pins[0] = f->pins[1] = f->pins[4] = f->pins[6] = f->pins[7] = f->pins[9] = true;
}

static void pixel_test(const struct s5400_board *b)
{
    struct pixel_fixture f;
    struct s5400_pixel_ops ops = {
        {b, &f, pixel_read, pixel_write, pause_us}, 0x1234, S5400_RESET_UNKNOWN,
        {test_bl1, sizeof test_bl1}, {test_loader, sizeof test_loader},
        verify_image, publish_image, acquire, supply, sample, drive, identity, prepare, tune,
        ready, attach, notify_cp, link_off, boot_poll, quiesce, release_cp
    };
    struct s5400_pixel s;
    memset(&s, 0, sizeof s);
    struct s5400_boot_report r;
    reset_fixture(&f, b);
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_INVALID && !f.verified);
    ops.reset = S5400_RESET_WA;
    ops.expected_device = 0;
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_INVALID && !f.verified);
    ops.expected_device = 0x1234;
    ops.loader.size = b->ipc.size;
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_INVALID && !f.verified);
    ops.loader.size = sizeof test_loader;
    f.bad_image = true;
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_BOOT_ERROR && !f.boot.accesses && !s.owned);
    reset_fixture(&f, b);
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_OK && r.phase == S5400_ONLINE);
    uint64_t wa_time = f.boot.time_us;
    assert(s5400_pixel_stop(&s));
    ops.reset = S5400_RESET_NORMAL;
    reset_fixture(&f, b);
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_OK && r.phase == S5400_ONLINE);
    assert(f.boot.time_us + 30050 == wa_time && f.boot.rings == 3 && f.tunes == 2);
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_BUSY);
    unsigned count = f.boot.accesses;
    f.no_quiet = true;
    assert(!s5400_pixel_stop(&s) && f.mapped == 6 && !f.releases);
    f.no_quiet = false;
    f.fail_unmap = 3;
    assert(!s5400_pixel_stop(&s) && f.mapped == 3 && s.mapped == 3 && s.owned);
    f.fail_unmap = 0;
    f.no_release = true;
    assert(!s5400_pixel_stop(&s) && !s.mapped && s.owned);
    f.no_release = false;
    assert(s5400_pixel_stop(&s) && s5400_pixel_stop(&s) && f.quiet == 2 && f.releases == 2);

    for (unsigned i = 1; i <= count; ++i) {
        reset_fixture(&f, b);
        f.boot.fail_at = i;
        assert(s5400_pixel_start(&s, &ops, &r) != S5400_OK);
        assert(!s.owned && !f.mapped && f.releases == 1);
    }
    for (unsigned i = 1; i <= 6; ++i) {
        reset_fixture(&f, b);
        f.fail_map = i;
        assert(s5400_pixel_start(&s, &ops, &r) == S5400_IO_ERROR);
        assert(!f.mapped && f.releases == 1 && !f.boot.links);
    }
    const uint32_t locks[] = {0x1213c704, 0x12141a80, 0x121425c0, 0x1214240c};
    for (unsigned i = 0; i < 4; ++i) {
        reset_fixture(&f, b);
        f.stuck_at = locks[i];
        assert(s5400_pixel_start(&s, &ops, &r) == S5400_TIMEOUT && r.phase == S5400_ROM_LINK);
        assert(!f.pins[9] && !f.mapped && !f.boot.rings && f.boot.time_us >= 420000);
    }
    reset_fixture(&f, b);
    ops.expected_device = 0x1235;
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_UNEXPECTED_ENDPOINT);
    assert(!f.boot.staged && !f.mapped && !s.owned);
    ops.expected_device = 0x1234;
    reset_fixture(&f, b);
    f.no_supply = true;
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_IO_ERROR && !f.boot.links);
    reset_fixture(&f, b);
    f.bad_pin = true;
    f.fail_unmap = 4;
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_IO_ERROR && r.cleanup_failed && s.owned);
    f.fail_unmap = 0;
    assert(s5400_pixel_stop(&s) && !s.owned);
    reset_fixture(&f, b);
    f.no_tune = true;
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_IO_ERROR && !f.pins[9]);
    reset_fixture(&f, b);
    f.boot.no_wake = true;
    assert(s5400_pixel_start(&s, &ops, &r) == S5400_TIMEOUT && r.phase == S5400_WAKE);
    printf("%s: Pixel reset, PHY, DMA rollback and %u injected I/O faults passed\n", b->name, count);
}
