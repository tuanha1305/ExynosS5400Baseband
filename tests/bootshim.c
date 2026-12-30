// Stand-in for Sec.c on QEMU virt only. No phone MMIO or DXE startup.
#include <libfdt.h>
#include "boot_fdt.h"

// BaseFdtLib dependencies for the freestanding test payload.
UINTN EFIAPI AsciiStrnLenS(const CHAR8 *p, UINTN n)
{
    UINTN i = 0;
    while (p && i < n && p[i]) ++i;
    return i;
}

UINTN EFIAPI AsciiStrLen(const CHAR8 *p)
{
    return AsciiStrnLenS(p, MAX_UINTN);
}

INTN EFIAPI CompareMem(const void *a, const void *b, UINTN n)
{
    const UINT8 *x = a, *y = b;
    for (UINTN i = 0; i < n; ++i)
        if (x[i] != y[i]) return x[i] - y[i];
    return 0;
}

void *EFIAPI ScanMem8(const void *p, UINTN n, UINT8 value)
{
    const UINT8 *s = p;
    for (UINTN i = 0; i < n; ++i)
        if (s[i] == value) return (void *)(s + i);
    return NULL;
}

void *EFIAPI CopyMem(void *d, const void *s, UINTN n)
{
    UINT8 *dst = d;
    const UINT8 *src = s;
    if ((UINTN)d < (UINTN)s) {
        for (UINTN i = 0; i < n; ++i) dst[i] = src[i];
    } else {
        while (n) { --n; dst[n] = src[n]; }
    }
    return d;
}

static void puts_uart(const char *p)
{
    while (*p)
        *(volatile UINT32 *)0x09000000 = *p++;
}

static void hex(UINT64 value)
{
    if (value > 15) hex(value >> 4);
    char s[] = {"0123456789abcdef"[value & 15], 0};
    puts_uart(s);
}

static void report(const char *name, struct boot_range r)
{
    puts_uart(name);
    hex(r.base);
    puts_uart("+");
    hex(r.size);
    puts_uart("\n");
}

void SecEntry(UINTN address)
{
    struct boot_fdt fdt;
    UINTN level;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(level));
    puts_uart("EL");
    hex(level >> 2);
    puts_uart("\n");
    if (address == (UINTN)SecEntry) {
        puts_uart("CONTROL: x0 is SecEntry\n");
        return;
    }
    // QEMU virt -m 512M. Never treat an arbitrary x0 as a readable pointer.
    if (address < 0x40000000 || address >= 0x60000000 ||
        read_boot_fdt((const void *)address, 0x60000000 - address, &fdt)) {
        puts_uart("FDT rejected\n");
        return;
    }
    for (unsigned i = 0; i < fdt.count; ++i)
        report("ram ", fdt.memory[i]);
    const char *labels[] = {"abl ", "pkvm ", "sec_dram ", "sec_pt "};
    for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i)
        if (fdt.reserved[i].size)
            report(labels[i], fdt.reserved[i]);
    if (fdt.framebuffer.size) {
        report("fb ", fdt.framebuffer);
        puts_uart(fdt.format);
        puts_uart(" width="); hex(fdt.width);
        puts_uart(" height="); hex(fdt.height);
        puts_uart(" stride="); hex(fdt.stride);
        puts_uart("\n");
    } else {
        puts_uart("no simple-framebuffer\n");
    }
    puts_uart("FDT captured\n");
}
