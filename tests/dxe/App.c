// This executable is present only on the FAT medium, outside the DXE FV.
#include <PiDxe.h>
#include <Library/BaseLib.h>
#include <Protocol/LoadedImage.h>
#include <Protocol/DevicePath.h>
#include <Protocol/SimpleFileSystem.h>
#include "Virt.h"

#ifdef STALLION_QEMU_LOADER
EFI_STATUS RunLoader(EFI_HANDLE handle, EFI_SYSTEM_TABLE *st, EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs);
#endif
EFI_STATUS RunScreen(EFI_BOOT_SERVICES *bs, BOOLEAN app);

EFI_STATUS EFIAPI AppEntry(EFI_HANDLE handle, EFI_SYSTEM_TABLE *st)
{
    EFI_LOADED_IMAGE_PROTOCOL *image;
    EFI_BOOT_SERVICES *bs = st->BootServices;
    VOID *bds, *fs;
    if (EFI_ERROR(bs->HandleProtocol(handle, &gEfiLoadedImageProtocolGuid, (VOID **)&image)) ||
        !image->FilePath || image->SystemTable != st || image->ImageCodeType != EfiLoaderCode ||
        EFI_ERROR(bs->HandleProtocol(image->ParentHandle, &gEfiBdsArchProtocolGuid, &bds)) ||
        EFI_ERROR(bs->HandleProtocol(image->DeviceHandle, &gEfiSimpleFileSystemProtocolGuid, &fs)))
        return EFI_LOAD_ERROR;
    FILEPATH_DEVICE_PATH *path = (VOID *)image->FilePath;
    if (path->Header.Type != MEDIA_DEVICE_PATH || path->Header.SubType != MEDIA_FILEPATH_DP ||
        ReadUnaligned16((UINT16 *)path->Header.Length) != SIZE_OF_FILEPATH_DEVICE_PATH + sizeof(VIRT_BOOT_PATH) ||
        StrnCmp(path->PathName, VIRT_BOOT_PATH, ARRAY_SIZE(VIRT_BOOT_PATH)))
        return EFI_LOAD_ERROR;
    EFI_STATUS status = RunScreen(bs, TRUE);
#ifdef STALLION_QEMU_LOADER
    if (!EFI_ERROR(status))
        return RunLoader(handle, st, fs);
#endif
    return status;
}
