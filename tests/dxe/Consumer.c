#include "Driver.h"
#include <Library/HobLib.h>
#include "boot_fdt.h"

EFI_STATUS EFIAPI ConsumerEntry(EFI_HANDLE handle, EFI_SYSTEM_TABLE *st)
{
    // Require an absolute reference to be fixed up at load time.
    static EFI_IMAGE_ENTRY_POINT volatile relocated = ConsumerEntry;
    EFI_BOOT_SERVICES *bs = st->BootServices;
    EFI_LOADED_IMAGE_PROTOCOL *self = from_volume(bs, handle, ConsumerEntry, &relocated);
    EFI_LOADED_IMAGE_PROTOCOL *provider;
    if (!self || EFI_ERROR(bs->LocateProtocol(&gStallionVmProtocolGuid, NULL, (VOID **)&provider)) ||
        !provider || provider->ImageBase == self->ImageBase ||
        provider->DeviceHandle != self->DeviceHandle || provider->SystemTable != st)
        return EFI_LOAD_ERROR;

    static const EFI_GUID guid = STALLION_FDT_HOB_GUID;
    EFI_HOB_GUID_TYPE *hob = GetFirstGuidHob(&guid);
    if (!hob || GET_GUID_HOB_DATA_SIZE(hob) != sizeof(struct boot_fdt))
        return EFI_NOT_FOUND;
    const struct boot_fdt *s = GET_GUID_HOB_DATA(hob);
    report(s->framebuffer.size ? "FV consumer panel\n" : "FV consumer no panel\n");
    report("DXE dispatch verified\n");
    for (;;) __asm__ volatile("wfe");
}
