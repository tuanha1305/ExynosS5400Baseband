#include "S5400Xnu.h"
#include "xnu_internal.h"

#ifdef KERNEL
#include <machine/machine_routines.h>
#include <mach/vm_param.h>
#include <vm/memory_types.h>
#else
/* ARM64 xnu-10063.141.1 private ABI. Keep this object out of other hosts. */
#define VM_WIMG_IO 7u
extern uintptr_t ml_io_map_unmappable(uintptr_t physical, size_t bytes, uint32_t flags);
extern void ml_io_unmap(uintptr_t address, size_t bytes);
#endif

#define IO_PAGE 4096u

static void unmap(struct s5400_xnu_mapping *m)
{
    if (m->words) {
        ml_io_unmap((uintptr_t)m->words, m->physical.size);
        m->words = NULL;
    }
}

static bool map(struct s5400_xnu_mapping *m, uint64_t base, uint32_t bytes)
{
    if (!bytes || ((base | bytes) & (IO_PAGE - 1)) || base > UINTPTR_MAX - bytes)
        return false;
    uintptr_t va = ml_io_map_unmappable((uintptr_t)base, bytes, VM_WIMG_IO);
    if (!va)
        return false;
    m->physical.base = base;
    m->physical.size = bytes;
    m->words = (volatile uint32_t *)va;
    return true;
}

void s5400_xnu_bus_close(struct s5400_xnu_bus *bus)
{
    if (!bus)
        return;
    unmap(&bus->doorbell);
    while (bus->count)
        unmap(&bus->regions[--bus->count]);
    bus->board = NULL;
    bus->ipc = bus->msi = NULL;
}

enum s5400_result s5400_xnu_bus_open(struct s5400_xnu_bus *bus,
                                     const struct s5400_board *board, size_t page_bytes,
                                     volatile uint32_t *ipc, volatile uint32_t *msi)
{
#ifdef KERNEL
    if (page_bytes != PAGE_SIZE)
        return S5400_INVALID;
#endif
    if (!bus || !board || page_bytes != IO_PAGE || !ipc || !msi || ipc == msi ||
        (((uintptr_t)ipc | (uintptr_t)msi) & (IO_PAGE - 1)))
        return S5400_INVALID;
    if (bus->board || bus->count)
        return S5400_BUSY;
    enum s5400_result status = s5400_xnu_admit(board);
    if (status != S5400_OK)
        return status;
    const struct s5400_pixel_profile *p = &board->pixel;
    /* Map only relevant blocks. No PMU, SysMMU, DMA RAM or full BAR aperture. */
    const struct s5400_window ranges[] = {
        board->elbi, {board->dbi.base, IO_PAGE}, {board->dbi.base + 0x300000, IO_PAGE},
        {board->config.base, IO_PAGE}, p->phy, p->pcs, {p->soc.base + 0x4000, IO_PAGE},
        {p->udbg.base + 0xc000, IO_PAGE}, {p->sysreg.base, IO_PAGE},
        {p->power.con & ~4095u, IO_PAGE}, {p->partial_n.con & ~4095u, IO_PAGE},
        {p->cp_wake.con & ~4095u, IO_PAGE}, {p->perst_n.con & ~4095u, IO_PAGE}
    };
    _Static_assert(sizeof ranges / sizeof ranges[0] == sizeof bus->regions / sizeof bus->regions[0],
                   "Tensor mapping count");
    for (unsigned i = 0; i < sizeof ranges / sizeof ranges[0]; ++i) {
        if (!map(&bus->regions[i], ranges[i].base, ranges[i].size)) {
            s5400_xnu_bus_close(bus);
            return S5400_IO_ERROR;
        }
        ++bus->count;
    }
    bus->ipc = ipc;
    bus->msi = msi;
    bus->board = board;
    return S5400_OK;
}

bool s5400_xnu_bus_bar(struct s5400_xnu_bus *bus, const struct s5400_window *bar)
{
    if (!bus || !bus->board)
        return false;
    if (!bar) {
        unmap(&bus->doorbell);
        return true;
    }
    const struct s5400_window *w = &bus->board->pixel.outbound;
    if (bus->doorbell.words || bar->size < IO_PAGE || bar->size > w->size ||
        (bar->size & (bar->size - 1)) || (bar->base & (bar->size - 1)) ||
        bar->base < w->base || bar->base - w->base > w->size - bar->size)
        return false;
    return map(&bus->doorbell, bar->base, IO_PAGE);
}

static volatile uint32_t *lookup(struct s5400_xnu_bus *bus, uint64_t addr, bool write)
{
    if (!bus || !bus->board || (addr & 3))
        return NULL;
    const struct s5400_board *b = bus->board;
    if (addr - b->ipc.base < IO_PAGE)
        return bus->ipc + (addr - b->ipc.base) / 4;
    if (addr - b->msi.base < IO_PAGE)
        return bus->msi + (addr - b->msi.base) / 4;
    if (addr - b->pixel.outbound.base < b->pixel.outbound.size)
        return addr == bus->doorbell.physical.base ? bus->doorbell.words : NULL;
    if (write && addr - b->config.base < b->config.size)
        return NULL;
    for (unsigned i = 0; i < bus->count; ++i) {
        const struct s5400_xnu_mapping *m = &bus->regions[i];
        uint64_t offset = addr - m->physical.base;
        if (offset < m->physical.size)
            return m->words + offset / 4;
    }
    return NULL;
}

bool s5400_xnu_bus_read(void *ctx, uint64_t addr, uint32_t *value)
{
    const volatile uint32_t *word = lookup(ctx, addr, false);
    if (!word || !value)
        return false;
    *value = *word;
#if defined(__aarch64__)
    __asm__ volatile("dmb oshld" ::: "memory");
#endif
    return true;
}

bool s5400_xnu_bus_write(void *ctx, uint64_t addr, uint32_t value)
{
    volatile uint32_t *word = lookup(ctx, addr, true);
    if (!word)
        return false;
#if defined(__aarch64__)
    __asm__ volatile("dmb osh" ::: "memory");
#endif
    *word = value;
    return true;
}
