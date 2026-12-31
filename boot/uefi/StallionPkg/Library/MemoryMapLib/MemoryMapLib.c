// Minimal SEC map. Never turn the Android RAM inventory into free memory.
#include <Library/MemoryMapLib.h>
#include <Library/PcdLib.h>
#ifdef STALLION_QEMU_PLATFORM
#include "Virt.h"
#endif

#define FD_BASE FixedPcdGet64(PcdFdBaseAddress)
#define FD_SIZE FixedPcdGet32(PcdFdSize)
#define STACK_BASE FixedPcdGet64(PcdCPUCoresStackBase)
#define STACK_SIZE FixedPcdGet32(PcdCPUCorePrimaryStackSize)
#define HEAP_BASE FixedPcdGet64(PcdStallionHeapBase)
#define HEAP_SIZE FixedPcdGet32(PcdStallionHeapSize)
#define UART_BASE FixedPcdGet64(PcdSerialRegisterBase)

#define REGION(base, size) \
    _Static_assert((base) && (size) && !(((base) | (size)) & EFI_PAGE_MASK) && \
                   (UINT64)(base) <= MAX_UINT64 - (size), "invalid " #base)
#define DISJOINT(a, an, b, bn) \
    _Static_assert((UINT64)(a) + (an) <= (b) || (UINT64)(b) + (bn) <= (a), \
                   #a " overlaps " #b)

REGION(FD_BASE, FD_SIZE);
REGION(STACK_BASE, STACK_SIZE);
REGION(HEAP_BASE, HEAP_SIZE);
REGION(UART_BASE, EFI_PAGE_SIZE);
DISJOINT(FD_BASE, FD_SIZE, STACK_BASE, STACK_SIZE);
DISJOINT(FD_BASE, FD_SIZE, HEAP_BASE, HEAP_SIZE);
DISJOINT(STACK_BASE, STACK_SIZE, HEAP_BASE, HEAP_SIZE);
DISJOINT(UART_BASE, EFI_PAGE_SIZE, FD_BASE, FD_SIZE);
DISJOINT(UART_BASE, EFI_PAGE_SIZE, STACK_BASE, STACK_SIZE);
DISJOINT(UART_BASE, EFI_PAGE_SIZE, HEAP_BASE, HEAP_SIZE);

#ifdef STALLION_QEMU_DXE
#define SEC_SIZE (DXE_BASE - FD_BASE)
REGION(FD_BASE, SEC_SIZE);
REGION(DXE_BASE, DXE_SIZE);
_Static_assert(DXE_BASE > FD_BASE && DXE_BASE + DXE_SIZE <= FD_BASE + FD_SIZE &&
               DXE_DATA > DXE_BASE && DXE_DATA < DXE_BASE + DXE_SIZE && !(DXE_DATA & EFI_PAGE_MASK),
               "invalid QEMU DXE layout");
#else
#define SEC_SIZE FD_SIZE
#endif

// MemoryPeim sorts the array in place. SEC emits the stack allocation HOB.
// Use the actual XP enum: the Silicium WRITE_BACK_XN alias expands to plain WB.
static EFI_MEMORY_REGION_DESCRIPTOR regions[] = {
#ifdef STALLION_QEMU_PLATFORM
#ifdef STALLION_QEMU_XNU
    {"GICv3 Distributor", 0x08000000, 0x10000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, DEVICE},
    {"GICv3 Redistributor", 0x080a0000, 0x20000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, DEVICE},
#else
    {"GICv2", 0x08000000, 0x20000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, DEVICE},
#endif
#endif
    {"UART", UART_BASE, EFI_PAGE_SIZE, AddDev, MMAP_IO, UNCACHEABLE, MmIO, DEVICE},
#ifdef STALLION_QEMU_PLATFORM
    {"fw_cfg", VIRT_FW_CFG, EFI_PAGE_SIZE, AddDev, MMAP_IO, UNCACHEABLE, MmIO, DEVICE},
#endif
    {"UEFI FD", FD_BASE, SEC_SIZE, AddMem, SYS_MEM, SYS_MEM_CAP | EFI_RESOURCE_ATTRIBUTE_READ_ONLY_PROTECTED, BsCode,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_RO},
#ifdef STALLION_QEMU_DXE
    // One module allocation covers both mappings. The VM publishes its HOBs.
    {"DXE Core", DXE_BASE, DXE_DATA - DXE_BASE, NoHob, SYS_MEM, SYS_MEM_CAP, Conv,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_RO},
    {"DXE Data", DXE_DATA, DXE_BASE + DXE_SIZE - DXE_DATA, NoHob, SYS_MEM, SYS_MEM_CAP, Conv,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_XP},
#endif
    {"UEFI Stack", STACK_BASE, STACK_SIZE, AddMem, SYS_MEM, SYS_MEM_CAP_XN, BsData,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_XP},
#ifdef STALLION_QEMU_PLATFORM
    // Private QEMU scanout, independent of any incoming framebuffer metadata.
#ifdef STALLION_QEMU_XNU
    // Publish a reserved resource to DXE, never a candidate for its page allocator.
    {"ramfb", VIRT_FB, VIRT_FB_LENGTH, AddMem, MEM_RES, SYS_MEM_CAP_XN, Reserv,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_XP},
#else
    {"ramfb", VIRT_FB, VIRT_FB_LENGTH, AddMem, SYS_MEM, SYS_MEM_CAP_XN, Reserv,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_XP},
#endif
#endif
#ifdef STALLION_QEMU_BDS
    {"FAT disk", VIRT_DISK, VIRT_DISK_SIZE, AddMem, SYS_MEM, SYS_MEM_CAP_XN, Reserv,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_XP},
#endif
#ifdef STALLION_QEMU_LOADER
    // Identity-mapped data only. The VM owns this entire diagnostic window.
    {"Handoff", VIRT_WINDOW, VIRT_WINDOW_SIZE, AddMem, SYS_MEM, SYS_MEM_CAP, EfiLoaderData,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_XP},
#endif
    // GCD requires tested RAM without the EXECUTION_PROTECTED resource bit
    // for its initial allocator. Keep XP in the actual translation tables.
    {"DXE Heap", HEAP_BASE, HEAP_SIZE, AddMem, SYS_MEM, SYS_MEM_CAP, Conv,
     ARM_MEMORY_REGION_ATTRIBUTE_WRITE_BACK_XP}
};

VOID GetMemoryMap(EFI_MEMORY_REGION_DESCRIPTOR **map, UINT8 *count)
{
    *map = regions;
    *count = ARRAY_SIZE(regions);
}
