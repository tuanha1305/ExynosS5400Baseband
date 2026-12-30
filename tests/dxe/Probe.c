// QEMU-only DebugAgentLib. Observe Mu after event and table initialization.
#include <PiDxe.h>
#include <Library/HobLib.h>
#include <Library/DebugAgentLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Library/BaseMemoryLib.h>
#include <Protocol/LoadedImage.h>
#include "boot_fdt.h"

static void uart(const char *s)
{
    while (*s)
        *(volatile UINT32 *)0x09000000 = *s++;
}

static void stop(const char *s)
{
    uart(s);
    for (;;) __asm__ volatile("wfe");
}

static VOID *table(const EFI_GUID *guid)
{
    for (UINTN i = 0; i < gST->NumberOfTableEntries; ++i) {
        EFI_CONFIGURATION_TABLE *item = &gST->ConfigurationTable[i];
        if (CompareGuid(guid, &item->VendorGuid))
            return item->VendorTable;
    }
    return NULL;
}

static void check_dxe(VOID *context)
{
    static const EFI_GUID guid = STALLION_FDT_HOB_GUID;
    EFI_LOADED_IMAGE_PROTOCOL *image = NULL;
    EFI_SYSTEM_TABLE *st = gST;
    EFI_BOOT_SERVICES *bs = st->BootServices;
    uart("DXE Core late init\n");
    if (st->Hdr.Signature != EFI_SYSTEM_TABLE_SIGNATURE ||
        bs->Hdr.Signature != EFI_BOOT_SERVICES_SIGNATURE ||
        EFI_ERROR(bs->HandleProtocol(gImageHandle, &gEfiLoadedImageProtocolGuid, (VOID **)&image)) ||
        !image || image->SystemTable != st || (UINTN)image->ImageBase != 0x42080000)
        stop("invalid loaded image\n");

    if ((UINTN)context == 0x44000000 || context != GetHobList() ||
        context != table(&gEfiHobListGuid))
        stop("DXE invalid HOB relocation\n");
    EFI_HOB_GUID_TYPE *hob = GetFirstGuidHob(&guid);
    if (!hob || GET_GUID_HOB_DATA_SIZE(hob) != sizeof(struct boot_fdt))
        stop("DXE missing snapshot\n");
    const struct boot_fdt *s = GET_GUID_HOB_DATA(hob);
    if (s->count != 1 || s->memory[0].base != 0x40000000 || s->memory[0].size != VM_RAM_SIZE)
        stop("DXE invalid RAM\n");
    if (s->framebuffer.size) {
        if (s->framebuffer.base != 0x55000000 || s->framebuffer.size != 0xb00000 ||
            s->width != 1080 || s->height != 2424 || s->stride != 4352 ||
            CompareMem(s->format, "x8r8g8b8", sizeof("x8r8g8b8")))
            stop("DXE invalid panel\n");
        uart("DXE HOB panel\n");
    } else {
        uart("DXE HOB no panel\n");
    }

    EFI_PHYSICAL_ADDRESS page = 0;
    if (EFI_ERROR(bs->AllocatePages(AllocateAnyPages, EfiBootServicesData, 1, &page)) ||
        page < 0x44000000 || page >= VM_HEAP_LIMIT || (page & EFI_PAGE_MASK))
        stop("DXE allocation failed\n");
    EFI_DXE_SERVICES *ds = table(&gEfiDxeServicesTableGuid);
    EFI_GCD_MEMORY_SPACE_DESCRIPTOR desc;
    if (!ds || ds->Hdr.Signature != DXE_SERVICES_SIGNATURE ||
        EFI_ERROR(ds->GetMemorySpaceDescriptor(page, &desc)) ||
        desc.GcdMemoryType != EfiGcdMemoryTypeSystemMemory)
        stop("DXE invalid memory descriptor\n");
    volatile UINT64 *buffer = (volatile UINT64 *)(UINTN)page;
    for (UINTN i = 0; i < EFI_PAGE_SIZE / sizeof(*buffer); ++i)
        buffer[i] = page ^ i;
    for (UINTN i = 0; i < EFI_PAGE_SIZE / sizeof(*buffer); ++i)
        if (buffer[i] != (page ^ i)) stop("DXE readback failed\n");
    if (EFI_ERROR(bs->FreePages(page, 1)))
        stop("DXE release failed\n");
    uart("DXE Boot Services verified\n");
    if (!GetFirstHob(EFI_HOB_TYPE_FV))
        stop("");
}

VOID EFIAPI InitializeDebugAgent(UINT32 phase, VOID *context, DEBUG_AGENT_CONTINUE next)
{
    if (phase == DEBUG_AGENT_INIT_DXE_CORE_LATE)
        check_dxe(context);
    if (next) next(context);
}

BOOLEAN EFIAPI SaveAndSetDebugTimerInterrupt(BOOLEAN enabled)
{
    (void)enabled;
    return FALSE;
}
