/* QEMU virt EL1 diagnostic. No Pixel MMIO or physical modem operations. */
#include <pexpert/arm64/boot.h>
#include <pexpert/device_tree.h>
#include "S5400Xnu.h"
#include "S5400StallionBoot.h"

#define PA 0x80000000ull
#define VA 0xffffff8000000000ull
#define WINDOW 0x10000000ull
#define UART 0x09000000ull
#define PAGE 4096
#define REG(name) ({ uint64_t val; __asm__ volatile("mrs %0, " #name : "=r"(val)); val; })
#define SET(name, val) __asm__ volatile("msr " #name ", %0" :: "r"((uint64_t)(val)) : "memory")

extern uint8_t args_blob[], tree_blob[], tree_end[], ro_start[], rw_start[], stack_guard[], stack_top[];
extern _Noreturn void enter_high(uintptr_t args, uintptr_t delta);

static void line(const char *s)
{
    volatile uint32_t *uart = (volatile uint32_t *)UART;
    while (*s) {
        while (uart[6] & (1u << 5)) {}
        *uart = (uint8_t)*s++;
    }
    *uart = '\n';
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
 * TTBR0 and TTBR1. Only the low range contains the PL011 device mapping. */
static _Alignas(PAGE) uint64_t low[512], high[512], io[512], ram[512], meta[512], image[512];
#define RO (1ull << 7)
#define NX ((1ull << 53) | (1ull << 54))
#define NORMAL ((1ull << 10) | (3ull << 8) | 3ull)

static void translate(void)
{
    low[0] = (uintptr_t)io | 3;
    low[2] = high[0] = (uintptr_t)ram | 3;
    io[UART >> 21] = UART | NX | (1u << 10) | (1u << 2) | 1;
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
    enum s5400_result result = s5400_stallion_boot_check(args, PA + 0x10000, 0x61306, 0x10000);
    if (result == S5400_INVALID)
        end("FAIL: memory-map");
    if (result != S5400_DISABLED)
        end("FAIL: stallion platform");
    line("SecureDT: boot_args and memory-map agree");
    end("PASS: stallion diagnostic, modem disabled");
}
