#ifndef EXYNOS_S5400_EARLY_H
#define EXYNOS_S5400_EARLY_H

#include "S5400.h"

#ifdef __cplusplus
extern "C" {
#endif

#define S5400_TIMER_INTID 27u
#define S5400_STALLION_HZ 24576000u

/* One CPU, IRQ masked, zeroed state, exclusive ownership of CNTV and PPI 27.
 * Supply the current CPU's awake GICv3 redistributor (RD + SGI frames),
 * Group 1 already configured and routed to EL1. Device mappings must be
 * fault-free. Only use before the OS claims the timer. */
struct s5400_early_timer {
    volatile uint32_t *rd;
    uint64_t saved_compare, deadline;
    uint32_t hz, saved_ctl;
    uint8_t saved_priority;
    bool armed;
};

uint64_t s5400_early_count(void);
bool s5400_early_timer_open(struct s5400_early_timer *timer, volatile uint32_t *rd,
                            size_t bytes, uint32_t expected_hz);
bool s5400_early_timer_arm(struct s5400_early_timer *timer, uint32_t us);
/* Service between interrupt acknowledge and EOI. The host owns both. */
bool s5400_early_timer_fire(struct s5400_early_timer *timer, uint32_t intid);
bool s5400_early_timer_cancel(struct s5400_early_timer *timer);
/* Retry on failure, keeping the CPU, timer and mapping reserved. */
bool s5400_early_timer_close(struct s5400_early_timer *timer);

/* One byte on a preconfigured and exclusively owned Exynos UART0.
 * The caller supplies the powered, fault-free 32-bit Device mapping. */
bool s5400_stallion_putc(volatile uint32_t *uart, size_t bytes, uint8_t value);

#ifdef __cplusplus
}
#endif
#endif
