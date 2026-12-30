#pragma once
#include <PiDxe.h>
#include <Protocol/LoadedImage.h>
#include <Protocol/FirmwareVolume2.h>

static void report(const char *s)
{
    while (*s)
        *(volatile UINT32 *)0x09000000 = *s++;
}

// Query the running CPU without writing to the code page.
static BOOLEAN writable(UINTN address)
{
    UINT64 el, par;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    if (el == 8)
        __asm__ volatile("at s1e2w, %0" :: "r"(address) : "memory");
    else
        __asm__ volatile("at s1e1w, %0" :: "r"(address) : "memory");
    __asm__ volatile("isb; mrs %0, par_el1" : "=r"(par) :: "memory");
    return !(par & 1);
}

static EFI_LOADED_IMAGE_PROTOCOL *from_volume(EFI_BOOT_SERVICES *bs, EFI_HANDLE handle,
                                               EFI_IMAGE_ENTRY_POINT entry,
                                               EFI_IMAGE_ENTRY_POINT volatile *relocated)
{
    EFI_LOADED_IMAGE_PROTOCOL *image;
    EFI_FIRMWARE_VOLUME2_PROTOCOL *volume;
    if (EFI_ERROR(bs->HandleProtocol(handle, &gEfiLoadedImageProtocolGuid, (VOID **)&image)) ||
        EFI_ERROR(bs->HandleProtocol(image->DeviceHandle, &gEfiFirmwareVolume2ProtocolGuid,
                                     (VOID **)&volume)))
        return NULL;
    UINTN pc = (UINTN)entry;
    UINTN base = (UINTN)image->ImageBase;
    if (*relocated != entry || writable(pc) || !writable((UINTN)relocated))
        return NULL;
    if (!volume || base < 0x44000000 || base >= 0x44100000 ||
        image->ImageSize > 0x44100000 - base || pc < base || pc - base >= image->ImageSize ||
        image->ImageCodeType != EfiBootServicesCode)
        return NULL;
    return image;
}
