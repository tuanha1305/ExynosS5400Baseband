#include "S5400Early.h"

#define READ_REG(reg) ({ uint64_t x; __asm__ volatile("mrs %0, " #reg : "=r"(x) :: "memory"); x; })
#define WRITE_REG(reg, value) __asm__ volatile("msr " #reg ", %0; isb" :: "r"((uint64_t)(value)) : "memory")
#define MASK (1u << S5400_TIMER_INTID)
#define SGI 0x10000u
#define RD(off) rd[(off) / 4]
#define LOCAL(off) RD(SGI + (off))
#define POLLS 100000u

static bool irq_masked(void)
{
    return (READ_REG(daif) & 0x80u) != 0;
}

static bool ready(volatile uint32_t *rd)
{
    __asm__ volatile("dsb sy" ::: "memory");
    for (unsigned i = 0; i < POLLS; ++i)
        if (!(RD(0) & (1u << 3))) /* GICR_CTLR.RWP */
            return true;
    return false;
}

uint64_t s5400_early_count(void)
{
    __asm__ volatile("isb" ::: "memory");
    return READ_REG(cntvct_el0);
}

bool s5400_early_timer_open(struct s5400_early_timer *t, volatile uint32_t *rd,
                            size_t bytes, uint32_t expected_hz)
{
    if (!t || t->rd || !rd || ((uintptr_t)rd & 4095) || bytes < 0x20000 ||
        !irq_masked() || !expected_hz || READ_REG(cntfrq_el0) != expected_hz ||
        !(READ_REG(icc_sre_el1) & 1) || !(READ_REG(icc_igrpen1_el1) & 1) ||
        READ_REG(icc_pmr_el1) <= 0x80 || (READ_REG(cntv_ctl_el0) & 1))
        return false;
    uint64_t mpidr = READ_REG(mpidr_el1);
    uint32_t affinity = (uint32_t)((mpidr & 0xffffffu) | ((mpidr >> 8) & 0xff000000u));
    if (!ready(rd) || RD(0x0c) != affinity || (RD(0x14) & 6) ||
        !(LOCAL(0x80) & MASK) || ((LOCAL(0x100) | LOCAL(0x200) | LOCAL(0x300)) & MASK) ||
        (LOCAL(0xc04) & (2u << ((S5400_TIMER_INTID - 16) * 2))))
        return false;
    t->rd = rd;
    t->hz = expected_hz;
    t->armed = false;
    t->saved_compare = READ_REG(cntv_cval_el0);
    t->saved_ctl = (uint32_t)READ_REG(cntv_ctl_el0) & 3u;
    volatile uint8_t *priority = (volatile uint8_t *)rd + SGI + 0x400 + S5400_TIMER_INTID;
    t->saved_priority = *priority;
    *priority = 0x80;
    __asm__ volatile("dsb sy" ::: "memory");
    LOCAL(0x100) = MASK;
    __asm__ volatile("dsb sy; isb" ::: "memory");
    return true;
}

bool s5400_early_timer_arm(struct s5400_early_timer *t, uint32_t us)
{
    if (!t || !t->rd || !irq_masked() || t->armed || !us || (READ_REG(cntv_ctl_el0) & 1))
        return false;
    uint64_t ticks = ((uint64_t)t->hz * us + 999999) / 1000000;
    t->deadline = s5400_early_count() + ticks;
    t->armed = true;
    WRITE_REG(cntv_cval_el0, t->deadline);
    WRITE_REG(cntv_ctl_el0, 1);
    return true;
}

bool s5400_early_timer_fire(struct s5400_early_timer *t, uint32_t intid)
{
    if (!t || !t->rd || !irq_masked() || !t->armed || intid != S5400_TIMER_INTID ||
        (READ_REG(cntv_ctl_el0) & 7) != 5)
        return false;
    WRITE_REG(cntv_ctl_el0, 0);
    t->armed = false;
    return true;
}

bool s5400_early_timer_cancel(struct s5400_early_timer *t)
{
    if (!t || !t->rd || !irq_masked())
        return false;
    volatile uint32_t *rd = t->rd;
    WRITE_REG(cntv_ctl_el0, 0);
    t->armed = false;
    __asm__ volatile("dsb sy" ::: "memory");
    LOCAL(0x280) = MASK;
    return ready(rd) && !((LOCAL(0x200) | LOCAL(0x300)) & MASK);
}

bool s5400_early_timer_close(struct s5400_early_timer *t)
{
    if (!t || !t->rd || !irq_masked())
        return false;
    volatile uint32_t *rd = t->rd;
    LOCAL(0x180) = MASK;
    if (!ready(rd) || !s5400_early_timer_cancel(t))
        return false;
    WRITE_REG(cntv_cval_el0, t->saved_compare);
    WRITE_REG(cntv_ctl_el0, t->saved_ctl);
    *((volatile uint8_t *)rd + SGI + 0x400 + S5400_TIMER_INTID) = t->saved_priority;
    __asm__ volatile("dsb sy" ::: "memory");
    t->rd = NULL;
    return true;
}

bool s5400_stallion_putc(volatile uint32_t *uart, size_t bytes, uint8_t value)
{
    if (!uart || ((uintptr_t)uart & 3) || bytes < 0x100 || (uart[1] & 12u) != 4u)
        return false;
    /* Wait for a completely idle transmitter. No FIFO depth or clock guesses. */
    for (unsigned i = 0; i < POLLS; ++i) {
        uint32_t status = uart[0x10 / 4];
        if (status == UINT32_MAX)
            return false;
        if (status & 4u) {
            uart[0x20 / 4] = value;
            __asm__ volatile("dsb oshst" ::: "memory");
            return true;
        }
    }
    return false;
}
