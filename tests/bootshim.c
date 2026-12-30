// QEMU virt services for the Mu SEC diagnostic. No phone MMIO.
#include <libfdt.h>
#include "boot_fdt.h"
#ifdef STALLION_QEMU_PLATFORM
#include "Virt.h"
#endif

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
#include <Library/PcdLib.h>
#include <Library/PrePiLib.h>
#include <Uefi/UefiSpec.h>
#include <Library/ArmMmuLib.h>
#include <AArch64Mmu.h>
#include <Library/MemoryMapHelperLib.h>
#include <Library/MemoryAllocationLib.h>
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
#define LENGTH FixedPcdGet32(PcdStallionHeapSize)
EFI_GUID gEfiHobMemoryAllocStackGuid = EFI_HOB_MEMORY_ALLOC_STACK_GUID;

INTN EFIAPI AsciiStriCmp(const CHAR8 *a, const CHAR8 *b)
{
    while (*a && *a == *b) { ++a; ++b; }
    return *a - *b;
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

// Ask the CPU about an address without dereferencing forbidden mappings.
static UINT64 translate(UINTN address, BOOLEAN write)
{
    UINT64 el, par;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    if (el == 8) {
        if (write) __asm__ volatile("at s1e2w, %0" :: "r"(address) : "memory");
        else __asm__ volatile("at s1e2r, %0" :: "r"(address) : "memory");
    } else {
        if (write) __asm__ volatile("at s1e1w, %0" :: "r"(address) : "memory");
        else __asm__ volatile("at s1e1r, %0" :: "r"(address) : "memory");
    }
    __asm__ volatile("isb; mrs %0, par_el1" : "=r"(par) :: "memory");
    return par;
}

static void verify_page(UINTN address, BOOLEAN readable, BOOLEAN writable)
{
    UINT64 read = translate(address, FALSE), write = translate(address, TRUE);
    const UINT64 mask = 0x0000fffffffff000ULL;
    if ((!(read & 1)) != readable || (!(write & 1)) != writable ||
        (readable && (read & mask) != (address & mask)) ||
        (writable && (write & mask) != (address & mask))) {
        puts_uart("mapping mismatch "); hex(address);
        puts_uart(" read="); hex(read); puts_uart(" write="); hex(write); puts_uart("\n");
        CpuDeadLoop();
    }
}

// AT checks read/write access. Inspect the live 4 KiB leaf for execute-never.
static void verify_xn(UINTN address, BOOLEAN xn)
{
    UINTN table = (UINTN)ArmGetTTBR0BaseAddress();
    UINTN tcr = ArmGetTCR(), t0sz = tcr & TCR_T0SZ_MASK;
    UINT64 mask = ArmReadCurrentEL() == AARCH64_EL2 ? TT_XN_MASK : TT_PXN_MASK | TT_UXN_MASK;
    if (t0sz < 16 || t0sz > 32 || (tcr & (3UL << 14)) != TCR_TG0_4KB)
        CpuDeadLoop();
    for (UINTN level = (t0sz - 16) / 9; level <= 3; ++level) {
        if (table < HEAP || table >= HEAP + LENGTH || (table & EFI_PAGE_MASK))
            CpuDeadLoop();
        UINTN index = (address >> (39 - level * 9)) & 511;
        UINT64 entry = ((volatile UINT64 *)table)[index];
        if (level == 3 || (entry & TT_TYPE_MASK) == TT_TYPE_BLOCK_ENTRY) {
            if ((entry & TT_TYPE_MASK) != (level == 3 ? TT_TYPE_BLOCK_ENTRY_LEVEL3 : TT_TYPE_BLOCK_ENTRY) ||
                (entry & mask) != (xn ? mask : 0))
                CpuDeadLoop();
            return;
        }
        if ((entry & TT_TYPE_MASK) != TT_TYPE_TABLE_ENTRY)
            CpuDeadLoop();
        table = entry & TT_ADDRESS_MASK_DESCRIPTION_TABLE;
    }
}

static void verify_mmu(const struct boot_fdt *s)
{
    UINTN root = (UINTN)ArmGetTTBR0BaseAddress();
    if (!ArmMmuEnabled() || root < HEAP || root >= HEAP + LENGTH || (root & EFI_PAGE_MASK))
        CpuDeadLoop();
    EFI_HOB_RESOURCE_DESCRIPTOR *r = GetFirstHob(EFI_HOB_TYPE_RESOURCE_DESCRIPTOR);
    while (r && r->PhysicalStart != HEAP)
        r = GetNextHob(EFI_HOB_TYPE_RESOURCE_DESCRIPTOR, GET_NEXT_HOB(r));
    if (!r || r->ResourceType != SYS_MEM || r->ResourceLength != LENGTH)
        CpuDeadLoop();

    unsigned stacks = 0, roots = 0;
    EFI_HOB_MEMORY_ALLOCATION *a = GetFirstHob(EFI_HOB_TYPE_MEMORY_ALLOCATION);
    while (a) {
        const EFI_HOB_MEMORY_ALLOCATION_HEADER *d = &a->AllocDescriptor;
        if (d->MemoryBaseAddress == 0x43000000) {
            if (!CompareGuid(&d->Name, &gEfiHobMemoryAllocStackGuid) || d->MemoryLength != 0x10000)
                CpuDeadLoop();
            ++stacks;
        }
        if (d->MemoryBaseAddress == HEAP && d->MemoryLength == LENGTH)
            CpuDeadLoop();
        if (d->MemoryBaseAddress == root && d->MemoryLength == EFI_PAGE_SIZE)
            ++roots;
        a = GetNextHob(EFI_HOB_TYPE_MEMORY_ALLOCATION, GET_NEXT_HOB(a));
    }
    if (stacks != 1 || roots != 1)
        CpuDeadLoop();
    verify_page(0x09000000, TRUE, TRUE); // PL011
    verify_page(0x42000000, TRUE, FALSE); // firmware
    verify_page(0x4300f000, TRUE, TRUE); // stack
    verify_page(HEAP, TRUE, TRUE);
    verify_page(root, TRUE, TRUE);
    verify_xn(0x42000000, FALSE);
    verify_xn(0x4300f000, TRUE);
    verify_xn(HEAP, TRUE);
    verify_xn(root, TRUE);
    verify_page(HEAP - EFI_PAGE_SIZE, FALSE, FALSE);
    verify_page(HEAP + LENGTH, FALSE, FALSE);
    if (s->framebuffer.size)
        verify_page(s->framebuffer.base, FALSE, FALSE);
    for (unsigned i = 0; i < BOOT_RESERVED_COUNT; ++i)
        if (s->reserved[i].size)
            verify_page(s->reserved[i].base, FALSE, FALSE);

    volatile UINT64 *page = AllocatePages(1);
    UINTN p = (UINTN)page;
    if (p < HEAP || p >= HEAP + LENGTH || (p & EFI_PAGE_MASK) || p == root)
        CpuDeadLoop();
    verify_page(p, TRUE, TRUE);
    for (UINTN i = 0; i < EFI_PAGE_SIZE / sizeof(*page); ++i)
        page[i] = 0xa55a000000000000ULL ^ (p + i);
    for (UINTN i = 0; i < EFI_PAGE_SIZE / sizeof(*page); ++i)
        if (page[i] != (0xa55a000000000000ULL ^ (p + i))) CpuDeadLoop();
    puts_uart("MMU active, mappings and RAM verified\n");
}

#ifdef STALLION_QEMU_DXE
EFI_GUID gEfiHobMemoryAllocModuleGuid = EFI_HOB_MEMORY_ALLOC_MODULE_GUID;

static void enter_dxe(void)
{
    // FILE_GUID from the pinned MdeModulePkg/Core/Dxe/DxeMain.inf.
    static const EFI_GUID core = {
        0xd6a2cb7f, 0x6a18, 0x4e2f, {0xb4, 0x3b, 0x99, 0x20, 0xa7, 0x33, 0x70, 0x0a}
    };
    verify_page(DXE_ENTRY, TRUE, FALSE);
    verify_page(DXE_DATA, TRUE, TRUE);
    verify_xn(DXE_ENTRY, FALSE);
    verify_xn(DXE_DATA, TRUE);
    BuildCpuHob(ArmGetPhysicalAddressBits(), 16);
    SetBootMode(BOOT_WITH_DEFAULT_SETTINGS);
    BuildResourceDescriptorHob(SYS_MEM, SYS_MEM_CAP, DXE_BASE, DXE_SIZE);
    BuildModuleHob(&core, DXE_BASE, DXE_SIZE, DXE_ENTRY);
#ifdef FV_BASE
    _Static_assert(FV_BASE >= 0x42000000 && FV_BASE + FV_SIZE <= DXE_BASE, "FV outside firmware");
    verify_page(FV_BASE, TRUE, FALSE);
#ifdef STALLION_QEMU_PLATFORM
    verify_page(0x08000000, TRUE, TRUE);
#ifdef STALLION_QEMU_XNU
    verify_page(0x080a0000, TRUE, TRUE);
#else
    verify_page(0x08010000, TRUE, TRUE);
#endif
    verify_page(VIRT_FW_CFG, TRUE, TRUE);
    verify_page(VIRT_FB, TRUE, TRUE);
    verify_page(VIRT_FB + VIRT_FB_LENGTH - EFI_PAGE_SIZE, TRUE, TRUE);
    verify_xn(VIRT_FB, TRUE);
#ifdef STALLION_QEMU_BDS
    if (EFI_ERROR(ArmSetMemoryAttributes(VIRT_DISK, VIRT_DISK_SIZE, EFI_MEMORY_RO | EFI_MEMORY_XP,
                                         EFI_MEMORY_RO | EFI_MEMORY_XP)))
        CpuDeadLoop();
    verify_page(VIRT_DISK, TRUE, FALSE);
    verify_page(VIRT_DISK + VIRT_DISK_SIZE - EFI_PAGE_SIZE, TRUE, FALSE);
    verify_xn(VIRT_DISK, TRUE);
#ifdef STALLION_QEMU_LOADER
    verify_page(VIRT_WINDOW, TRUE, TRUE);
    verify_page(VIRT_WINDOW + VIRT_WINDOW_SIZE - EFI_PAGE_SIZE, TRUE, TRUE);
    verify_xn(VIRT_WINDOW, TRUE);
    verify_page(VIRT_WINDOW - EFI_PAGE_SIZE, FALSE, FALSE);
#endif
#endif
#endif
    BuildFvHob(FV_BASE, FV_SIZE);
#endif
    ((VOID (EFIAPI *)(VOID *))(UINTN)DXE_ENTRY)(GetHobList());
    CpuDeadLoop();
}
#endif

void StallionSecResult(EFI_STATUS status)
{
    print_level();
    if (EFI_ERROR(status)) {
        if (ArmMmuEnabled()) CpuDeadLoop();
        if (*(volatile UINT16 *)HEAP == EFI_HOB_TYPE_HANDOFF)
            puts_uart("failed after heap write\n");
        if (status == EFI_ACCESS_DENIED)
            puts_uart("map rejected\n");
        else if (status == EFI_COMPROMISED_DATA)
            puts_uart("FDT rejected\n");
        else
            puts_uart("unexpected SEC failure\n");
        return;
    }
    const struct boot_fdt *s = stallion_snapshot();
    if ((UINTN)GetHobList() != HEAP || (UINTN)s < HEAP || (UINTN)s > HEAP + LENGTH - sizeof(*s))
        CpuDeadLoop();
    verify_mmu(s);
    // Re-enter the real PEIM with a heap outside the published RAM bank.
    if (MemoryPeim(STALLION_DTB_END, LENGTH) != EFI_ACCESS_DENIED ||
        stallion_range_in_ram(s, HEAP + 1, LENGTH) ||
        stallion_range_in_ram(s, HEAP, 0) ||
        stallion_range_in_ram(s, MAX_UINT64 - 4095, 4096) ||
        stallion_range_in_ram(s, STALLION_DTB_END, LENGTH))
        CpuDeadLoop();
    puts_uart("PEIM rejected out-of-bank heap\n");
    dump_snapshot(s);
#ifdef STALLION_QEMU_DXE
    enter_dxe();
#endif
}
#endif
