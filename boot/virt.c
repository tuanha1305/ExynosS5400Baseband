/* QEMU virt EL1 diagnostic. No Pixel MMIO or physical modem operations. */
#include <pexpert/arm64/boot.h>
#include <pexpert/device_tree.h>
#include "S5400Xnu.h"
#include "S5400Early.h"
#include "S5400StallionBoot.h"

// The EFI loader populates these six words after validating the VM GOP.
_Static_assert(offsetof(boot_args, Video) == 40 && sizeof(Boot_Video) == 48 &&
               offsetof(Boot_Video, v_baseAddr) == 0 && offsetof(Boot_Video, v_display) == 8 &&
               offsetof(Boot_Video, v_rowBytes) == 16 && offsetof(Boot_Video, v_width) == 24 &&
               offsetof(Boot_Video, v_height) == 32 && offsetof(Boot_Video, v_depth) == 40,
               "unexpected XNU Boot_Video layout");

#define PA 0x80000000ull
#define VA 0xffffff8000000000ull
#define WINDOW 0x10000000ull
#define UART 0x09000000ull
#define GICD 0x08000000ull
#define GICR 0x080a0000ull
#define UART_INTID 33u
#define UART_TX (1u << 5)
#define PAGE 4096
#define REG(name) ({ uint64_t val; __asm__ volatile("mrs %0, " #name : "=r"(val)); val; })
#define SET(name, val) __asm__ volatile("msr " #name ", %0" :: "r"((uint64_t)(val)) : "memory")

extern uint8_t args_blob[], tree_blob[], tree_end[], ro_start[], rw_start[], stack_guard[], stack_top[];
extern _Noreturn void enter_high(uintptr_t args, uintptr_t delta);

static void line(const char *s)
{
    volatile uint32_t *uart = (volatile uint32_t *)UART;
    do {
        unsigned budget = 100000;
        while (uart[6] & (1u << 5))
            if (!--budget)
                return;
        *uart = *s ? (uint8_t)*s : '\n';
    } while (*s++);
}

static _Noreturn void end(const char *s)
{
    line(s);
    /* PSCI SYSTEM_OFF for the virtual machine. */
    __asm__ volatile("movz x0, #0x8400, lsl #16; movk x0, #8; hvc #0" ::: "x0", "memory");
    for (;;) __asm__ volatile("wfi");
}

_Noreturn void exception(void)
{
    end("FAIL: exception");
}

_Noreturn void dt_panic(void)
{
    end("FAIL: SecureDT panic");
}

int strcmp(const char *a, const char *b)
{
    while (*a && *a == *b) {
        ++a;
        ++b;
    }
    return (unsigned char)*a - (unsigned char)*b;
}

/* 39-bit translation, 4 KiB granule. Share the two RAM tables between
 * TTBR0 and TTBR1. Only the low range contains GIC and PL011 mappings. */
static _Alignas(PAGE) uint64_t low[512], high[512], io[512], ram[512], meta[512], image[512];
static _Alignas(PAGE) uint64_t gic_pages[512], serial_pages[512];
#define RO (1ull << 7)
#define NX ((1ull << 53) | (1ull << 54))
#define NORMAL ((1ull << 10) | (3ull << 8) | 3ull)

static void translate(void)
{
    low[0] = (uintptr_t)io | 3;
    low[2] = high[0] = (uintptr_t)ram | 3;
    const uint64_t device = NX | (1u << 10) | (1u << 2) | 3;
    io[UART >> 21] = (uintptr_t)serial_pages | 3;
    serial_pages[0] = UART | device;
    io[GICD >> 21] = (uintptr_t)gic_pages | 3;
    gic_pages[0] = GICD | device;
    gic_pages[6] = (GICD + 0x6000) | device; /* GICD_IROUTER */
    gic_pages[(GICR - GICD) / PAGE] = GICR | device;
    gic_pages[(GICR + 0x10000 - GICD) / PAGE] = (GICR + 0x10000) | device;
    ram[0] = (uintptr_t)meta | 3;
    ram[1] = (uintptr_t)image | 3;
    meta[16] = (uintptr_t)args_blob | NORMAL | RO | NX;
    for (uintptr_t a = (uintptr_t)tree_blob; a < (uintptr_t)tree_end; a += PAGE)
        meta[(a - PA) / PAGE] = a | NORMAL | RO | NX;
    for (uintptr_t a = PA + 0x200000; a < (uintptr_t)stack_top; a += PAGE) {
        if (a == (uintptr_t)stack_guard)
            continue;
        uint64_t flags = a < (uintptr_t)ro_start ? RO | (1ull << 54) :
                         a < (uintptr_t)rw_start ? RO | NX : NX;
        image[(a - PA - 0x200000) / PAGE] = a | NORMAL | flags;
    }
    /* Attr0 normal WB, Attr1 device nGnRnE. Inner shareable table walks. */
    uint64_t tcr = 25 | (25ull << 16) | (2ull << 30) | (3ull << 12) |
                   (3ull << 28) | (5ull << 8) | (5ull << 24);
    __asm__ volatile("dsb sy" ::: "memory");
    SET(mair_el1, 0xff);
    SET(tcr_el1, tcr);
    SET(ttbr0_el1, low);
    SET(ttbr1_el1, high);
    __asm__ volatile("isb; tlbi vmalle1; dsb sy; isb" ::: "memory");
    SET(sctlr_el1, REG(sctlr_el1) | 1);
    __asm__ volatile("isb" ::: "memory");
}

_Noreturn void early(const boot_args *args)
{
    line("EL1: before MMU");
    if (REG(CurrentEL) != 4 || (REG(sctlr_el1) & 1) ||
        args->Revision != kBootArgsRevision2 || args->Version != kBootArgsVersion2 ||
        args->physBase != PA || args->virtBase != VA || args->memSize != WINDOW ||
        args->memSizeActual != WINDOW || args->topOfKernelData != PA + 0x400000 ||
        (uintptr_t)args != PA + 0x10000 || (uintptr_t)args->deviceTreeP != VA + 0x20000 ||
        args->deviceTreeLength != (uintptr_t)tree_end - (uintptr_t)tree_blob)
        end("FAIL: boot_args");
    uintptr_t delta = args->virtBase - args->physBase;
    translate();
    enter_high((uintptr_t)args + delta, delta);
}

/* Ask the CPU to walk the active tables without touching the target page. */
static uint64_t translation(uintptr_t address, bool write)
{
    if (write)
        __asm__ volatile("at s1e1w, %0; isb" :: "r"(address) : "memory");
    else
        __asm__ volatile("at s1e1r, %0; isb" :: "r"(address) : "memory");
    return REG(par_el1);
}

static void retire_identity(const boot_args *args)
{
    low[2] = 0;
    __asm__ volatile("dsb ishst; tlbi vmalle1; dsb ish; isb" ::: "memory");
    uintptr_t tree = (uintptr_t)args->deviceTreeP;
    uint64_t walk = translation(tree, false);
    if ((walk & 1) || (walk & 0x0000fffffffff000ull) != PA + 0x20000 ||
        !(translation(tree, true) & 1) || !(translation(PA + 0x20000, false) & 1) ||
        !(translation(PA + 0x200000, false) & 1) ||
        !(translation((uintptr_t)stack_guard, false) & 1) ||
        !(translation(0xea400000, false) & 1) || !(translation(0xf6200000, false) & 1))
        end("FAIL: page permissions");
    line("EL1: low RAM unmapped, read-only ADT, IPC and MSI inaccessible");
}

static struct s5400_early_timer timer;
static volatile unsigned delivered, tx_irqs;

void service_irq(void)
{
    uint32_t id = (uint32_t)REG(icc_iar1_el1) & 0xffffffu;
    if (id >= 1020 && id <= 1023)
        return;
    if (id == UART_INTID) {
        volatile uint32_t *uart = (volatile uint32_t *)UART;
        if (uart[0x40 / 4] != UART_TX || tx_irqs)
            end("FAIL: unexpected PL011 IRQ");
        uart[0x38 / 4] = 0;
        uart[0x44 / 4] = UART_TX;
        ++tx_irqs;
    } else {
        if (!s5400_early_timer_fire(&timer, id) || s5400_early_count() < timer.deadline)
            end("FAIL: unexpected IRQ");
        ++delivered;
    }
    __asm__ volatile("dsb sy" ::: "memory");
    SET(icc_eoir1_el1, id);
    __asm__ volatile("isb" ::: "memory");
}

static bool clear_bits(volatile uint32_t *p, uint32_t mask)
{
    for (unsigned i = 0; i < 100000; ++i)
        if (!(*p & mask))
            return true;
    return false;
}

/* Only QEMU owns a cold, single-security-state GIC here. On a phone these
 * global operations must stay with the platform interrupt controller. */
static void virt_gic(void)
{
    volatile uint32_t *dist = (volatile uint32_t *)GICD;
    volatile uint32_t *rd = (volatile uint32_t *)GICR;
    SET(icc_sre_el1, REG(icc_sre_el1) | 1);
    __asm__ volatile("isb" ::: "memory");
    if (!(REG(icc_sre_el1) & 1) || !(dist[0] & 0x40))
        end("FAIL: GIC security state");
    rd[0x14 / 4] &= ~2u;
    if (!clear_bits(&rd[0x14 / 4], 4))
        end("FAIL: redistributor asleep");
    dist[0] = 0x10; /* affinity routing, groups disabled */
    if (!clear_bits(dist, 1u << 31))
        end("FAIL: affinity routing");
    rd[0x10080 / 4] |= 1u << S5400_TIMER_INTID;
    dist[0x84 / 4] |= 2u; /* QEMU PL011, SPI 1 in Group 1 */
    *((volatile uint8_t *)dist + 0x400 + UART_INTID) = 0x80;
    *(volatile uint64_t *)(GICD + 0x6000 + 8 * UART_INTID) = 0; /* CPU0 */
    dist[0] = 0x12; /* enable Group 1 */
    if (!clear_bits(dist, 1u << 31))
        end("FAIL: distributor");
    __asm__ volatile("dsb sy" ::: "memory");
    SET(icc_ctlr_el1, REG(icc_ctlr_el1) & ~2ull); /* EOI also deactivates */
    SET(icc_pmr_el1, 0xff);
    SET(icc_igrpen1_el1, 1);
    __asm__ volatile("isb" ::: "memory");
    line("GICv3: Group 1 enabled on CPU0");
}

static void timer_test(void)
{
    volatile uint32_t *rd = (volatile uint32_t *)GICR;
    uint32_t hz = (uint32_t)REG(cntfrq_el0);
    uint64_t saved = REG(cntv_cval_el0);
    uint64_t ctl = REG(cntv_ctl_el0) & 3;
    volatile uint8_t *priority = (volatile uint8_t *)rd + 0x10400 + S5400_TIMER_INTID;
    uint8_t original = *priority;
    if (hz < 1000000 || s5400_early_timer_open(&timer, rd, 0x20000, hz - 1) ||
        s5400_early_timer_open(&timer, rd, 4096, hz) ||
        !s5400_early_timer_open(&timer, rd, 0x20000, hz))
        end("FAIL: timer open");
    if (s5400_early_timer_arm(&timer, 0) || !s5400_early_timer_arm(&timer, 1000) ||
        s5400_early_timer_arm(&timer, 500) || !s5400_early_timer_cancel(&timer))
        end("FAIL: timer cancellation");
    /* Also cancel after expiry while IRQ delivery is masked. */
    if (!s5400_early_timer_arm(&timer, 500))
        end("FAIL: pending timer");
    uint64_t limit = timer.deadline + hz / 2;
    while (!(REG(cntv_ctl_el0) & 4) && s5400_early_count() < limit) {}
    if (!(REG(cntv_ctl_el0) & 4) || !s5400_early_timer_cancel(&timer) || delivered)
        end("FAIL: cancel expired timer");
    for (unsigned round = 1; round <= 3; ++round) {
        if (!s5400_early_timer_arm(&timer, 1000u * round))
            end("FAIL: timer rearm");
        uint64_t deadline = timer.deadline;
        if (round == 1) {
            while (!(REG(cntv_ctl_el0) & 4) && s5400_early_count() < deadline + hz / 2) {}
            if (delivered || !(REG(daif) & 0x80))
                end("FAIL: IRQ masked");
            if (!(REG(cntv_ctl_el0) & 4))
                end("FAIL: timer expired status");
            if (s5400_early_timer_fire(&timer, 30))
                end("FAIL: wrong INTID");
        }
        __asm__ volatile("msr daifclr, #2; isb" ::: "memory");
        while (delivered < round && s5400_early_count() < deadline + hz / 2) {}
        __asm__ volatile("msr daifset, #2; isb" ::: "memory");
        if (delivered != round || timer.armed || (REG(cntv_ctl_el0) & 1))
            end("FAIL: timer IRQ");
    }
    if (!s5400_early_timer_close(&timer) || timer.rd || REG(cntv_cval_el0) != saved ||
        (REG(cntv_ctl_el0) & 3) != ctl || *priority != original ||
        ((rd[0x10100 / 4] | rd[0x10200 / 4] | rd[0x10300 / 4]) & (1u << S5400_TIMER_INTID)))
        end("FAIL: timer restore");
    line("CNTV: 3 IRQs on INTID 27, masked expiry, rearm and restore passed");
}

static void serial_irq_test(void)
{
    volatile uint32_t *dist = (volatile uint32_t *)GICD;
    volatile uint32_t *uart = (volatile uint32_t *)UART;
    if (uart[0x38 / 4] || (dist[0x104 / 4] & 2u))
        end("FAIL: PL011 IRQ busy");
    uart[0x44 / 4] = UART_TX;
    dist[0x284 / 4] = 2u; /* clear stale SPI 1 */
    dist[0x104 / 4] = 2u;
    uart[0x38 / 4] = UART_TX;
    uart[0] = '>';
    __asm__ volatile("dsb sy" ::: "memory");
    if (uart[0x40 / 4] != UART_TX || tx_irqs)
        end("FAIL: PL011 TX status");
    uint64_t limit = s5400_early_count() + REG(cntfrq_el0) / 2;
    __asm__ volatile("msr daifclr, #2; isb" ::: "memory");
    while (!tx_irqs && s5400_early_count() < limit) {}
    __asm__ volatile("msr daifset, #2; isb" ::: "memory");
    dist[0x184 / 4] = 2u;
    if (!clear_bits(dist, 1u << 31) || tx_irqs != 1 || uart[0x40 / 4] ||
        ((dist[0x104 / 4] | dist[0x204 / 4] | dist[0x304 / 4]) & 2u))
        end("FAIL: PL011 IRQ drain");
    line(" PL011: TX IRQ on INTID 33 acknowledged and drained");
}

static void console_test(void)
{
    /* The guest console is PL011. Exercise the Exynos path on private RAM. */
    static volatile uint32_t uart[64];
    if (s5400_stallion_putc(uart, sizeof uart, 'x'))
        end("FAIL: UART mode");
    uart[1] = 4;
    if (s5400_stallion_putc(uart, sizeof uart, 'x') || uart[8])
        end("FAIL: UART timeout");
    uart[4] = 4;
    if (s5400_stallion_putc(uart, 32, 'x') || !s5400_stallion_putc(uart, sizeof uart, 'S') ||
        uart[8] != 'S' || uart[1] != 4)
        end("FAIL: UART data");
    line("UART: PL011 console, simulated Exynos TX and timeout passed");
}

_Noreturn void late(const boot_args *args)
{
    uintptr_t pc, sp;
    __asm__ volatile("adr %0, .; mov %1, sp" : "=r"(pc), "=r"(sp));
    if (!(REG(sctlr_el1) & 1) || pc - VA >= 0x400000 || sp - VA >= 0x400000 ||
        (uintptr_t)args != VA + 0x10000 || args->deviceTreeP != tree_blob)
        end("FAIL: virtual mapping");
    line("EL1: MMU on, high PC and stack");
    retire_identity(args);
    SecureDTInit(args->deviceTreeP, args->deviceTreeLength);
    s5400_stallion_kernel_entry(args);
    enum s5400_result result = s5400_stallion_boot_result;
    if (result == S5400_INVALID)
        end("FAIL: memory-map");
    if (result != S5400_DISABLED)
        end("FAIL: stallion platform");
    DTEntry entry;
    const void *bank = NULL;
    unsigned size = 0;
    if (SecureDTLookupEntry(NULL, "/options", &entry) != kSuccess ||
        SecureDTLookupEntry(NULL, "/defaults", &entry) != kSuccess ||
        SecureDTLookupEntry(NULL, "/chosen", &entry) != kSuccess ||
        SecureDTGetProperty(entry, "nvram-proxy-data", &bank, &size) != kSuccess ||
        !bank || size != 8192)
        end("FAIL: platform nodes");
    line("SecureDT: arm_init adapter accepted disabled Stallion and guest platform nodes");
    console_test();
    virt_gic();
    timer_test();
    serial_irq_test();
    end("PASS: stallion diagnostic, modem disabled");
}
