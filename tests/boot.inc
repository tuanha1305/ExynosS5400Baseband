#include "S5400Stallion.h"

/* Artificial endpoint. No firmware bytes or physical memory are used. */
struct boot_fixture {
    struct s5400_stallion host;
    uint32_t elbi[0x1100/4], dbi[0x900/4], atu[7], mem[7], ep[6], msi[20], ipc[0x808/4];
    unsigned accesses, fail_at, writes, stops, rings, links, staged, wake, init, ep_reads;
    uint64_t time_us;
    bool mem_busy, mem_timeout, mem_corrupt;
    bool busy, occupied, no_link, bad_route, lost, stuck, stale, error, deny;
    bool bad_command, no_wake, no_init, no_ipc, cleanup_error, runtime_mismatch;
};

static uint32_t *reg_ptr(struct boot_fixture *f, uint64_t a)
{
    assert(!(a & 3));
    if (a >= 0x12100000 && a < 0x12101100)
        return &f->elbi[(a - 0x12100000) / 4];
    if (a >= 0x12400000 && a < 0x12400900)
        return &f->dbi[(a - 0x12400000) / 4];
    if (a >= 0x12700000 && a < 0x1270001c)
        return &f->atu[(a - 0x12700000) / 4];
    if (a >= 0x12700200 && a < 0x1270021c)
        return &f->mem[(a - 0x12700200) / 4];
    if (a >= 0x40ffe000 && a < 0x40ffe018) {
        assert(f->elbi[0x2c8/4] == 0x11);
        assert(f->atu[0] == 4 && f->atu[1] == 0x80000000u);
        assert(f->atu[2] == 0x40ffe000 && !f->atu[3] && f->atu[4] == 0x40ffffff);
        assert(f->atu[5] == 0x01000000 && !f->atu[6]);
        ++f->ep_reads;
        return &f->ep[(a - 0x40ffe000) / 4];
    }
    if (a >= 0xf6200000 && a < 0xf6200050)
        return &f->msi[(a - 0xf6200000) / 4];
    assert(a >= 0xea400000 && a < 0xea400808);
    return &f->ipc[(a - 0xea400000) / 4];
}

static bool rc_read(void *ctx, uint64_t a, uint32_t *value)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    if (++f->accesses == f->fail_at)
        return false;
    *value = *reg_ptr(f, a);
    if (f->no_ipc && a == 0xea400004)
        *value = 0;
    if (a == 0x40ffe000 && f->lost)
        f->elbi[0x2c8/4] = 0;
    return true;
}

static bool rc_write(void *ctx, uint64_t a, uint32_t value)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    if (++f->accesses == f->fail_at)
        return false;
    assert(a < 0x40ffe000 || (a >= 0xf6200000 && a < 0xf6200050) ||
           (a >= 0xea400000 && a < 0xea400028) || a == 0xea400800 || a == 0xea400804);
    ++f->writes;
    *reg_ptr(f, a) = value;
    if (a == 0x12100054) {
        bool runtime = f->links == 2;
        assert(value == 1 && f->elbi[0x74/4] == 1);
        assert(f->elbi[0x3a0/4] == 2 && f->elbi[0x3bc/4] == 0x111);
        assert(f->elbi[0x3a8/4] == 0x80000000u && f->elbi[0x474/4] == 1);
        assert(f->elbi[0x1078/4] == 1 && f->dbi[0x98/4] == 0x25);
        assert(f->dbi[0xa0/4] == (runtime ? 0x43u : 0x41u));
        assert(f->dbi[0x710/4] == (runtime ? 0x30001u : 0x10001u));
        assert(f->dbi[0x80c/4] == (runtime ? 0x201u : 0x101u));
        if (!f->no_link)
            f->elbi[0x2c8/4] = 0x11;
    }
    if (a == 0x12700204 && f->mem_corrupt)
        f->mem[4] += 4096;
    if (a == 0x12700204 && f->mem_timeout)
        f->mem[1] = 0;
    if (a == 0x12700004 && f->bad_route)
        f->atu[5] = 0x02000000;
    return true;
}

static void pause_us(void *ctx, uint32_t us)
{
    ((struct boot_fixture *)ctx)->time_us += us;
}

static bool acquire(void *ctx)
{
    return !((struct boot_fixture *)ctx)->busy;
}

static bool power_cp(void *ctx)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    assert(f->msi[4] == 0);
    return true;
}

static bool prepare(void *ctx, bool runtime)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    assert(f->links == (runtime ? 1u : 0u));
    ++f->links;
    f->elbi[0x3bc/4] = 0x100;
    f->elbi[0x3a8/4] = 0x80000fffu;
    f->dbi[0x98/4] = 0xffff002fu;
    if (f->mem_busy)
        f->mem[1] = 0x80000000u;
    if (f->occupied)
        f->atu[1] = 0x80000000u;
    f->dbi[1] = 1u << 20;
    f->dbi[6] = 0x10100;
    f->dbi[0x34/4] = 0x70;
    f->dbi[0x70/4] = 0x00420010;
    f->dbi[0x7c/4] = 0x100023;
    f->dbi[0x80/4] = runtime ? 0x20230000 : 0x20110000;
    f->dbi[0xa0/4] = 0xffff0040;
    f->dbi[0x710/4] = f->dbi[0x80c/4] = 1;
    f->ep[0] = runtime && f->runtime_mismatch ? 0x5678144d : 0x1234144d;
    f->ep[2] = 0x07800001;
    return true;
}

static bool attach(void *ctx, bool runtime)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    assert(!f->elbi[0x74/4] && f->links == (runtime ? 2u : 1u));
    assert(f->mem[0] == 0 && f->mem[1] == 0x80000000u);
    assert(f->mem[2] == 0x40000000 && !f->mem[3] && f->mem[4] == 0x401fffff);
    assert(f->mem[5] == 0x40000000 && !f->mem[6]);
    if (f->stale)
        f->msi[4] = 0x3fff;
    return true;
}

static bool stage(void *ctx, enum s5400_phase phase, uint64_t addr, uint32_t size)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    assert(f->rings == f->staged && f->staged < 2);
    assert(phase == (f->staged ? S5400_LOADER : S5400_BL1));
    assert(addr == 0xea410000 && size == (f->staged ? 8192u : 4096u));
    ++f->staged;
    return !f->deny;
}

static bool notify_cp(void *ctx, uint32_t mask)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    if (f->rings == 2) {
        assert(mask == 0x10000 && f->ipc[0x800/4] == 0xc2 && f->init == 1);
        for (unsigned i = 2; i < 10; ++i)
            assert(f->ipc[i] == 0);
        ++f->rings;
        return true;
    }
    assert(mask == 0x10000 && f->msi[5] == 0xea410000 && f->msi[6] == 0);
    assert(f->msi[7] == (f->rings ? 8192u : 4096u));
    ++f->rings;
    if (!f->stuck)
        f->msi[4] = f->rings == 1 ? 0x3fff : 0xffff;
    if (f->error)
        f->msi[2] = 1;
    return true;
}

static bool link_off(void *ctx)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    assert(f->rings == 2 && !f->msi[4]);
    f->elbi[0x54/4] = f->elbi[0x2c8/4] = f->atu[1] = f->mem[1] = 0;
    return true;
}

static enum s5400_result boot_poll(void *ctx, enum s5400_phase phase)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    if (phase == S5400_WAKE) {
        assert(f->links == 1);
        ++f->wake;
        return f->no_wake || f->wake < 2 ? S5400_MORE : S5400_OK;
    }
    assert(phase == S5400_IPC_INIT && f->links == 2);
    ++f->init;
    if (f->no_init)
        return S5400_MORE;
    memset(f->ipc, 0xff, sizeof f->ipc);
    f->ipc[0x804/4] = f->bad_command ? 0xc7u : 0xc8u;
    return S5400_OK;
}

static bool stop_cp(void *ctx)
{
    struct boot_fixture *f = (struct boot_fixture *)ctx;
    ++f->stops;
    return !f->cleanup_error;
}

static void boot_test(const struct s5400_board *b)
{
    struct boot_fixture f;
    struct s5400_boot_ops ops = {
        { b, &f, rc_read, rc_write, pause_us }, 0x1234, 4096, 8192,
        acquire, power_cp, prepare, attach, stage, notify_cp, link_off, boot_poll, stop_cp
    };
    struct s5400_boot_report r;
    memset(&f, 0, sizeof f);
    ops.loader_size = UINT32_MAX;
    assert(s5400_boot(&ops, &r) == S5400_INVALID && !f.accesses);
    ops.loader_size = 8192;
    ops.expected_device = 0;
    assert(s5400_boot(&ops, &r) == S5400_INVALID && !f.accesses);
    ops.expected_device = 0x1234;
    f.busy = true;
    assert(s5400_boot(&ops, &r) == S5400_BUSY && !f.accesses && !f.stops);
    f.busy = false;
    assert(s5400_boot(&ops, &r) == S5400_OK && r.phase == S5400_ONLINE);
    assert(r.rom.speed == 1 && r.runtime.speed == 3 && r.runtime.width == 2);
    assert(f.rings == 3 && f.wake == 2 && f.init == 1 && !f.stops && !r.cleanup_failed);
    unsigned accesses = f.accesses;
    unsigned writes = f.writes;
    struct s5400_report check;
    assert(s5400_rc_inspect(&ops.rc, &check) == S5400_OK && f.writes == writes);
    boot_arg = 0;
    unsigned reads_before = f.accesses;
    assert(s5400_xnu_rc_inspect(&ops.rc) == S5400_DISABLED && f.accesses == reads_before);
    boot_arg = 1;
    ops.rc.write = NULL;
    assert(s5400_xnu_rc_inspect(&ops.rc) == S5400_OK && f.writes == writes);
    ops.rc.write = rc_write;
    assert(stop_cp(&f));
    /* Fail each register operation in the successful trace, one at a time. */
    for (unsigned i = 1; i <= accesses; ++i) {
        memset(&f, 0, sizeof f);
        f.fail_at = i;
        assert(s5400_boot(&ops, &r) != S5400_OK);
        assert(f.stops == 1 && !r.cleanup_failed && r.phase != S5400_ONLINE);
    }
#define FAIL_CASE(flag, expected, at) do { \
    memset(&f, 0, sizeof f); f.flag = true; \
    assert(s5400_boot(&ops, &r) == (expected)); \
    assert(r.phase == (at) && f.stops == 1); \
} while (0)
    FAIL_CASE(occupied, S5400_BUSY, S5400_ROM_LINK);
    assert(!f.ep_reads && f.writes == 2);
    FAIL_CASE(mem_busy, S5400_BUSY, S5400_ROM_LINK);
    assert(!f.ep_reads && f.writes == 2);
    FAIL_CASE(mem_corrupt, S5400_BAD_CONFIG, S5400_ROM_LINK);
    assert(!f.ep_reads);
    FAIL_CASE(mem_timeout, S5400_TIMEOUT, S5400_ROM_LINK);
    assert(!f.ep_reads);
    FAIL_CASE(no_link, S5400_TIMEOUT, S5400_ROM_LINK);
    assert(!f.ep_reads && f.time_us == 200000 + b->perst_delay_us + 48000);
    FAIL_CASE(bad_route, S5400_BAD_CONFIG, S5400_ROM_LINK);
    assert(!f.ep_reads);
    FAIL_CASE(lost, S5400_IO_ERROR, S5400_ROM_LINK);
    assert(f.ep_reads == 1 && !f.staged);
    FAIL_CASE(stale, S5400_BOOT_ERROR, S5400_BL1);
    assert(!f.rings);
    FAIL_CASE(deny, S5400_BOOT_ERROR, S5400_BL1);
    assert(!f.rings);
    FAIL_CASE(stuck, S5400_TIMEOUT, S5400_BL1);
    FAIL_CASE(error, S5400_BOOT_ERROR, S5400_BL1);
    assert(r.error == 1);
    FAIL_CASE(no_wake, S5400_TIMEOUT, S5400_WAKE);
    assert(f.wake == 200 && f.links == 1);
    FAIL_CASE(runtime_mismatch, S5400_UNEXPECTED_ENDPOINT, S5400_RUNTIME_LINK);
    FAIL_CASE(no_init, S5400_TIMEOUT, S5400_IPC_INIT);
    assert(f.init == 750);
    FAIL_CASE(bad_command, S5400_BOOT_ERROR, S5400_IPC_INIT);
    assert(f.rings == 2 && f.ipc[0] == UINT32_MAX);
    FAIL_CASE(no_ipc, S5400_NOT_READY, S5400_IPC_INIT);
#undef FAIL_CASE
    memset(&f, 0, sizeof f);
    f.cleanup_error = true;
    ops.expected_device = 0x5678;
    assert(s5400_boot(&ops, &r) == S5400_UNEXPECTED_ENDPOINT);
    assert(!f.staged && !f.rings && r.cleanup_failed && f.stops == 1);
    printf("%s: two-stage boot and %u injected I/O faults passed\n", b->name, accesses);
}
