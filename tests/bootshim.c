// QEMU virt services for the Mu SEC diagnostic. No phone MMIO or DXE startup.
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

static void print_level(void)
{
    UINTN level;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(level));
    puts_uart("EL");
    hex(level >> 2);
    puts_uart("\n");
}

#ifdef STALLION_CONTROL
void SecEntry(UINTN address)
{
    print_level();
    if (address == (UINTN)SecEntry)
        puts_uart("CONTROL: x0 is SecEntry\n");
}
#else
#include "sec_fdt.h"
#include "Sec.h"
#include <Library/HobLib.h>
#include <Library/ArmMmuLib.h>
#include <Library/MemoryMapHelperLib.h>
#include <Library/SortLib.h>
#include <Library/CacheMaintenanceLib.h>
#include <Guid/MemoryAllocationHob.h>

static void report(const char *name, struct boot_range r)
{
    puts_uart(name);
    hex(r.base);
    puts_uart("+");
    hex(r.size);
    puts_uart("\n");
}

static void dump_snapshot(const struct boot_fdt *s)
{
    for (unsigned i = 0; i < s->count; ++i)
        report("ram ", s->memory[i]);
    const char *labels[] = {"abl ", "pkvm ", "sec_dram ", "sec_pt "};
    for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i)
        if (s->reserved[i].size)
            report(labels[i], s->reserved[i]);
    if (s->framebuffer.size) {
        report("fb ", s->framebuffer);
        puts_uart(s->format);
        puts_uart(" width="); hex(s->width);
        puts_uart(" height="); hex(s->height);
        puts_uart(" stride="); hex(s->stride);
        puts_uart("\n");
    } else {
        puts_uart("no simple-framebuffer\n");
    }
    puts_uart("FDT HOB captured\n");
}

#define HEAP 0x44000000
#define LENGTH 0x100000
EFI_GUID gEfiHobMemoryAllocStackGuid = EFI_HOB_MEMORY_ALLOC_STACK_GUID;

void GetMemoryMap(EFI_MEMORY_REGION_DESCRIPTOR **map, UINT8 *count)
{
    static EFI_MEMORY_REGION_DESCRIPTOR heap = {
        "DXE Heap", HEAP, LENGTH, AddMem, SYS_MEM, SYS_MEM_CAP, EfiConventionalMemory,
        ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK
    };
    *map = &heap;
    *count = 1;
}

// Only one region, with an exact name. No ordering or case folding is needed.
INTN EFIAPI AsciiStriCmp(const CHAR8 *a, const CHAR8 *b)
{
    while (*a && *a == *b) { ++a; ++b; }
    return *a - *b;
}

void EFIAPI PerformQuickSort(void *p, UINTN count, UINTN size, SORT_COMPARE cmp)
{
    (void)p; (void)size; (void)cmp;
    if (count != 1) CpuDeadLoop();
}

GUID *EFIAPI CopyGuid(GUID *dest, const GUID *src)
{
    return CopyMem(dest, src, sizeof(*src));
}

BOOLEAN EFIAPI CompareGuid(const GUID *a, const GUID *b)
{
    return CompareMem(a, b, sizeof(*a)) == 0;
}

void *EFIAPI ZeroMem(void *ptr, UINTN size)
{
    for (UINTN i = 0; i < size; ++i) ((UINT8 *)ptr)[i] = 0;
    return ptr;
}

#undef memset
#undef memcpy
void *memset(void *ptr, int c, size_t n)
{
    for (size_t i = 0; i < n; ++i) ((UINT8 *)ptr)[i] = (UINT8)c;
    return ptr;
}

void *memcpy(void *d, const void *s, size_t n)
{
    return CopyMem(d, s, n);
}

void EFIAPI CpuDeadLoop(void)
{
    puts_uart("unexpected dead loop\n");
    for (;;) __asm__ volatile("wfe");
}

__attribute__((aligned(2048))) void SecVectorTable(void) { CpuDeadLoop(); }

void *EFIAPI InvalidateDataCacheRange(void *address, UINTN size)
{
    (void)size;
    return address;
}

// End of the VM path through MemoryPeim. Inspect its work without enabling
// an MMU configured with only a single synthetic region.
EFI_STATUS EFIAPI ArmConfigureMmu(ARM_MEMORY_REGION_DESCRIPTOR *table, void **base, UINTN *size)
{
    (void)base; (void)size;
    const EFI_HOB_RESOURCE_DESCRIPTOR *resource = GetFirstHob(EFI_HOB_TYPE_RESOURCE_DESCRIPTOR);
    if (!resource || resource->PhysicalStart != HEAP || resource->ResourceLength != LENGTH ||
        resource->ResourceType != SYS_MEM || table[0].PhysicalBase != HEAP ||
        table[0].VirtualBase != HEAP || table[0].Length != LENGTH || table[1].Length)
        return EFI_DEVICE_ERROR;
    puts_uart("PEIM resource and translation table OK\n");
    return EFI_SUCCESS;
}

void StallionSecResult(EFI_STATUS status)
{
    print_level();
    if (EFI_ERROR(status)) {
        if (*(volatile UINT16 *)HEAP == EFI_HOB_TYPE_HANDOFF)
            puts_uart("failed after heap write\n");
        if (status == EFI_ACCESS_DENIED)
            puts_uart("heap rejected\n");
        else if (status == EFI_COMPROMISED_DATA)
            puts_uart("FDT rejected\n");
        else
            puts_uart("unexpected SEC failure\n");
        return;
    }
    const struct boot_fdt *s = stallion_snapshot();
    if ((UINTN)GetHobList() != HEAP || (UINTN)s < HEAP || (UINTN)s > HEAP + LENGTH - sizeof(*s))
        CpuDeadLoop();
    // Re-enter the real PEIM with a heap outside the published RAM bank.
    if (MemoryPeim(0x60000000, LENGTH) != EFI_ACCESS_DENIED ||
        stallion_heap_in_ram(s, HEAP + 1, LENGTH) ||
        stallion_heap_in_ram(s, HEAP, 0) ||
        stallion_heap_in_ram(s, MAX_UINT64 - 4095, 4096) ||
        stallion_heap_in_ram(s, 0x60000000, LENGTH))
        CpuDeadLoop();
    puts_uart("PEIM rejected out-of-bank heap\n");
    dump_snapshot(s);
}
#endif
