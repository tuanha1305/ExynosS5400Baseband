/* Test-only XNU address space. Device pages and coherent RAM are distinct. */
#include "S5400Xnu.h"

#ifdef __cplusplus
#define PAGE_ALIGN alignas(4096)
#else
#define PAGE_ALIGN _Alignas(4096)
#endif
PAGE_ALIGN static uint32_t fake_io[14][0x5000 / 4];
PAGE_ALIGN static uint32_t fake_ipc[1024], fake_msi[1024];
#undef PAGE_ALIGN
static unsigned map_depth, fail_mapping;
static const uint32_t map_phys[] = {0x12100000, 0x12400000, 0x12700000, 0x40ffe000,
    0x12140000, 0x12120000, 0x12114000, 0x1213c000, 0x12020000,
    0x10840000, 0x10c40000, 0x154e0000, 0x12040000, 0x40010000};
static const size_t map_lengths[] = {8192, 4096, 4096, 4096, 12288, 20480, 4096,
    4096, 4096, 4096, 4096, 4096, 4096, 4096};

#ifdef __cplusplus
extern "C" {
#endif
uintptr_t ml_io_map_unmappable(uintptr_t physical, size_t bytes, uint32_t flags)
{
    assert(map_depth < 14 && physical == map_phys[map_depth] && flags == 7);
    assert(bytes == map_lengths[map_depth]);
    if (fail_mapping == map_depth + 1)
        return 0;
    return (uintptr_t)fake_io[map_depth++];
}

void ml_io_unmap(uintptr_t address, size_t bytes)
{
    assert(map_depth);
    --map_depth;
    assert(address == (uintptr_t)fake_io[map_depth] && bytes == map_lengths[map_depth]);
}
#ifdef __cplusplus
}
#endif

static void bus_test(const struct s5400_board *b)
{
    struct s5400_xnu_bus bus;
    memset(&bus, 0, sizeof bus);
    assert(s5400_xnu_bus_open(&bus, b, 16384, fake_ipc, fake_msi) == S5400_INVALID);
    assert(s5400_xnu_bus_open(&bus, b, 4096, fake_ipc, fake_ipc) == S5400_INVALID);
    for (fail_mapping = 1; fail_mapping <= 13; ++fail_mapping) {
        assert(s5400_xnu_bus_open(&bus, b, 4096, fake_ipc, fake_msi) == S5400_IO_ERROR);
        assert(!bus.board && !map_depth);
    }
    assert(s5400_xnu_bus_open(&bus, b, 4096, fake_ipc, fake_msi) == S5400_OK);
    assert(s5400_xnu_bus_open(&bus, b, 4096, fake_ipc, fake_msi) == S5400_BUSY);
    assert(map_depth == 13);
    const struct s5400_window bar = {0x40010000, 65536}, bad = {0x40200000, 4096};
    assert(!s5400_xnu_bus_bar(&bus, &bad));
    assert(!s5400_xnu_bus_bar(&bus, &bar) && !bus.doorbell.words);
    fail_mapping = 0;
    assert(s5400_xnu_bus_bar(&bus, &bar) && !s5400_xnu_bus_bar(&bus, &bar));
    uint32_t value;
    for (unsigned i = 0; i < 14; ++i) {
        fake_io[i][0] = i;
        assert(s5400_xnu_bus_read(&bus, map_phys[i], &value) && value == i);
        assert(s5400_xnu_bus_write(&bus, map_phys[i], 123) == (i != 3));
    }
    assert(s5400_xnu_bus_write(&bus, b->ipc.base + 0x800, 0xc2) && fake_ipc[0x800/4] == 0xc2);
    assert(s5400_xnu_bus_write(&bus, b->msi.base + 0x10, 2) && fake_msi[4] == 2);
    const uint64_t excluded[] = {0, 0x15463ec4, 0x12060000, 0x40fff000, 0xea401000,
        0x40010004, 0x13120000, 0x12400001, 0x12401000, 0xf6201000, UINT64_MAX - 3};
    for (size_t i = 0; i < sizeof excluded / sizeof excluded[0]; ++i) {
        assert(!s5400_xnu_bus_read(&bus, excluded[i], &value));
        assert(!s5400_xnu_bus_write(&bus, excluded[i], 1));
    }
    assert(s5400_xnu_bus_bar(&bus, NULL) && map_depth == 13);
    assert(!s5400_xnu_bus_write(&bus, bar.base, 1));
    assert(s5400_xnu_bus_bar(&bus, &bar));
    s5400_xnu_bus_close(&bus);
    s5400_xnu_bus_close(&bus);
    assert(!map_depth && !s5400_xnu_bus_read(&bus, b->dbi.base, &value));
}
