#include "Driver.h"

// Publish our loaded image so the dependent driver can check its origin.
EFI_STATUS EFIAPI ProviderEntry(EFI_HANDLE handle, EFI_SYSTEM_TABLE *st)
{
    // Require an absolute reference to be fixed up at load time.
    static EFI_IMAGE_ENTRY_POINT volatile relocated = ProviderEntry;
    EFI_BOOT_SERVICES *bs = st->BootServices;
    EFI_LOADED_IMAGE_PROTOCOL *self = from_volume(bs, handle, ProviderEntry, &relocated);
    if (!self)
        return EFI_LOAD_ERROR;
    EFI_STATUS status = bs->InstallProtocolInterface(&handle, &gStallionVmProtocolGuid,
                                                    EFI_NATIVE_INTERFACE, self);
    if (!EFI_ERROR(status))
        report("FV provider installed\n");
    return status;
}
