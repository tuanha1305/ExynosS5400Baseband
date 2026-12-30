// Freestanding QEMU diagnostic. No EFI headers, libraries or callbacks.
#include <stdint.h>
#include "Virt.h"
typedef uint8_t UINT8;
typedef uint32_t UINT32;
typedef uintptr_t UINTN;
#include "Pixels.h"

__asm__(".section .text.start,\"ax\"\n"
        ".global _start\n"
        "_start:\n"
        "mov x4, sp\n"
        "adr x5, _start\n"
        "b payload_main\n");

static _Noreturn void finish(const char *s)
{
    while (*s) *(volatile uint32_t *)0x09000000 = *s++;
    for (;;) __asm__ volatile("wfe");
}

static int equal(const uint8_t *p, const char *value)
{
    while (*value && *p == (uint8_t)*value) { ++p; ++value; }
    return !*value && !*p;
}

// Walk the root properties, respecting the ADT's four-byte padding.
static int stallion(const uint32_t *tree, uint32_t length)
{
    if (length < 8 || length > 0x1e0000) return 0;
    uint32_t offset = 8;
    for (uint32_t i = 0; i < tree[0]; ++i) {
        if (length - offset < 36) return 0;
        const uint8_t *key = (const uint8_t *)tree + offset;
        uint32_t n = tree[offset / 4 + 8] & 0xffffff;
        offset += 36;
        uint32_t padded = (n + 3) & ~3u;
        if (padded > length - offset) return 0;
        if (equal(key, "compatible"))
            return n >= sizeof("google,stallion") && equal(key + 36, "google,stallion");
        offset += padded;
    }
    return 0;
}

_Noreturn void payload_main(const uint64_t *args, uintptr_t x1, uintptr_t x2, uintptr_t x3,
                            uintptr_t sp, uintptr_t pc)
{
    uintptr_t daif, el;
    __asm__ volatile("mrs %0, daif; mrs %1, CurrentEL" : "=r"(daif), "=r"(el));
    if ((uintptr_t)args != 0x80010000 || x1 || x2 || x3 || sp != 0x80400000 ||
        pc != 0x80201000 || (daif & 0x3c0) != 0x3c0 || (el != 4 && el != 8))
        finish("Payload entry mismatch\n");
    uintptr_t result;
    if (el == 8)
        __asm__ volatile("at s1e2w, %1; isb; mrs %0, par_el1" : "=r"(result) : "r"(pc));
    else
        __asm__ volatile("at s1e1w, %1; isb; mrs %0, par_el1" : "=r"(result) : "r"(pc));
    if (!(result & 1)) finish("Writable payload code\n");
    volatile uint64_t *data = (volatile uint64_t *)0x80202000;
    if (data[0] != 0x5354414c4c494f4eULL) finish("Payload data mismatch\n");
    for (unsigned i = 1; i < 512; ++i)
        if (data[i]) finish("Payload BSS mismatch\n");
    data[511] = pc;
    if (data[511] != pc || args[0] != 0x20002 || args[1] != 0xffffff8000000000ULL ||
        args[2] != VIRT_WINDOW || args[3] != VIRT_WINDOW_SIZE || args[4] != sp ||
        args[12] != args[1] + 0x20000 ||
        !stallion((const uint32_t *)(args[12] - args[1] + args[2]), (uint32_t)args[13]))
        finish("Payload handoff mismatch\n");
    raw_fill(84, 1300, 912, 260, 0x09131f);
    text_pixels(raw_fill, 169, 1320, 14, "MACH-O VM", 0xeaf5ff);
    text_pixels(raw_fill, 309, 1480, 6, "ARM64 RUNNING", 0x61efd0);
    __asm__ volatile("dsb sy" ::: "memory");
    finish(el == 8 ? "Stallion payload verified at EL2\n" : "Stallion payload verified at EL1\n");
}
