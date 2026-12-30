// QEMU-only boot policy. The DXE core calls Entry after dispatch finishes.
#include <PiDxe.h>
#include <Library/BaseMemoryLib.h>
#include <Library/DevicePathLib.h>
#include <Library/MemoryAllocationLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/Bds.h>
#include <Protocol/BlockIo.h>
#include <Protocol/LoadedImage.h>
#include <Protocol/SimpleFileSystem.h>
#include "Virt.h"

static void report(const char *s)
{
    while (*s) *(volatile UINT32 *)0x09000000 = *s++;
}

static _Noreturn void halt(const char *s)
{
    report(s);
    for (;;) __asm__ volatile("wfe");
}

// One synthetic removable medium. QEMU preloads the bytes before SEC.
static EFI_BLOCK_IO_MEDIA media = {
    .MediaId = 1, .RemovableMedia = TRUE, .MediaPresent = TRUE, .ReadOnly = TRUE,
    .BlockSize = 512, .IoAlign = 1, .LastBlock = VIRT_DISK_SIZE / 512 - 1
};

static EFI_STATUS EFIAPI reset(EFI_BLOCK_IO_PROTOCOL *io, BOOLEAN extended)
{
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI read_blocks(EFI_BLOCK_IO_PROTOCOL *io, UINT32 id, EFI_LBA lba,
                                     UINTN size, VOID *out)
{
    if (id != media.MediaId) return EFI_MEDIA_CHANGED;
    if (size % media.BlockSize) return EFI_BAD_BUFFER_SIZE;
    if (!out || lba > media.LastBlock || size / media.BlockSize > media.LastBlock + 1 - lba)
        return EFI_INVALID_PARAMETER;
    CopyMem(out, (VOID *)(UINTN)(VIRT_DISK + lba * media.BlockSize), size);
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI write_blocks(EFI_BLOCK_IO_PROTOCOL *io, UINT32 id, EFI_LBA lba,
                                      UINTN size, VOID *in)
{
    return EFI_WRITE_PROTECTED;
}

static EFI_STATUS EFIAPI flush(EFI_BLOCK_IO_PROTOCOL *io)
{
    return EFI_SUCCESS;
}

static EFI_HANDLE mount_disk(void)
{
    static EFI_BLOCK_IO_PROTOCOL io = {
        EFI_BLOCK_IO_PROTOCOL_REVISION, &media, reset, read_blocks, write_blocks, flush
    };
    static struct {
        VENDOR_DEVICE_PATH vendor;
        EFI_DEVICE_PATH_PROTOCOL end;
    } path = {
        {{HARDWARE_DEVICE_PATH, HW_VENDOR_DP, {sizeof(VENDOR_DEVICE_PATH), 0}},
         {0xe07f3588, 0x4d8e, 0x46cd, {0xb3,0xcf,0x14,0x32,0x22,0x4f,0x9a,0x03}}},
        {END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, {sizeof(EFI_DEVICE_PATH_PROTOCOL), 0}}
    };
    EFI_HANDLE disk = NULL;
    if (EFI_ERROR(gBS->InstallMultipleProtocolInterfaces(&disk, &gEfiBlockIoProtocolGuid, &io,
                                                       &gEfiDevicePathProtocolGuid, &path, NULL)))
        halt("BDS block device failed\n");
    UINT8 sector[512];
    if (io.WriteBlocks(&io, media.MediaId, 0, sizeof(sector), sector) != EFI_WRITE_PROTECTED ||
        io.ReadBlocks(&io, media.MediaId, media.LastBlock + 1, sizeof(sector), sector) != EFI_INVALID_PARAMETER)
        halt("BDS block checks failed\n");
    if (EFI_ERROR(gBS->ConnectController(disk, NULL, NULL, TRUE)))
        halt("BDS controller failed\n");
    EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs;
    if (EFI_ERROR(gBS->HandleProtocol(disk, &gEfiSimpleFileSystemProtocolGuid, (VOID **)&fs)))
        halt("BDS no filesystem\n");
    report("BDS FAT mounted\n");
    return disk;
}

// Load the pinned UEFI support drivers from the same firmware volume as BDS.
static void start_storage(void)
{
    static const EFI_GUID drivers[] = {
        {0xcd3bafb6,0x50fb,0x4fe8,{0x8e,0x4e,0xab,0x74,0xd2,0xc1,0xa6,0x00}}, // EnglishDxe
        {0x6b38f7b4,0xad98,0x40e9,{0x90,0x93,0xac,0xa2,0xb5,0xa2,0x53,0xc4}}, // DiskIoDxe
        {0x961578fe,0xb6b7,0x44c3,{0xaf,0x35,0x6b,0xc7,0x05,0xcd,0x2b,0x1f}}  // Fat
    };
    EFI_LOADED_IMAGE_PROTOCOL *self;
    if (EFI_ERROR(gBS->HandleProtocol(gImageHandle, &gEfiLoadedImageProtocolGuid, (VOID **)&self)))
        halt("BDS missing image\n");
    EFI_DEVICE_PATH_PROTOCOL *fv = DevicePathFromHandle(self->DeviceHandle);
    if (!fv) halt("BDS missing volume path\n");
    for (UINTN i = 0; i < ARRAY_SIZE(drivers); ++i) {
        MEDIA_FW_VOL_FILEPATH_DEVICE_PATH file = {
            {MEDIA_DEVICE_PATH, MEDIA_PIWG_FW_FILE_DP, {sizeof(file), 0}}, drivers[i]
        };
        EFI_DEVICE_PATH_PROTOCOL *path = AppendDevicePathNode(fv, &file.Header);
        if (!path) halt("BDS path failed\n");
        EFI_HANDLE driver = NULL;
        EFI_STATUS status = gBS->LoadImage(FALSE, gImageHandle, path, NULL, 0, &driver);
        FreePool(path);
        if (EFI_ERROR(status)) halt("BDS driver load failed\n");
        if (EFI_ERROR(gBS->StartImage(driver, NULL, NULL))) halt("BDS driver start failed\n");
    }
    report("BDS storage ready\n");
}

static VOID EFIAPI boot(EFI_BDS_ARCH_PROTOCOL *self)
{
    report("BDS entered\n");
    VOID *graphics;
    if (EFI_ERROR(gBS->LocateProtocol(&gEfiGraphicsOutputProtocolGuid, NULL, &graphics)))
        halt("BDS no display\n");
    start_storage();
    EFI_HANDLE disk = mount_disk();
    EFI_DEVICE_PATH_PROTOCOL *path = FileDevicePath(disk, VIRT_BOOT_PATH);
    if (!path) halt("BDS path failed\n");
    EFI_HANDLE app = NULL;
    EFI_STATUS status = gBS->LoadImage(TRUE, gImageHandle, path, NULL, 0, &app);
    FreePool(path);
    if (EFI_ERROR(status)) {
        if (app) gBS->UnloadImage(app);
        if (status == EFI_NOT_FOUND) halt("BDS boot file missing\n");
        if (status == EFI_LOAD_ERROR || status == EFI_UNSUPPORTED) halt("BDS boot file rejected\n");
        halt("BDS boot load failed\n");
    }
    EFI_LOADED_IMAGE_PROTOCOL *image;
    if (EFI_ERROR(gBS->HandleProtocol(app, &gEfiLoadedImageProtocolGuid, (VOID **)&image)) ||
        image->ImageCodeType != EfiLoaderCode || image->ImageDataType != EfiLoaderData ||
        image->DeviceHandle != disk || image->ParentHandle != gImageHandle) {
        gBS->UnloadImage(app);
        halt("BDS wrong image\n");
    }
    report("BDS loaded BOOTAA64.EFI\n");
    if (gBS->StartImage(app, NULL, NULL) != EFI_SUCCESS)
        halt("BDS application failed\n");
    halt("BDS application returned\n");
}

EFI_STATUS EFIAPI InstallBds(EFI_HANDLE handle, EFI_SYSTEM_TABLE *st)
{
    static EFI_BDS_ARCH_PROTOCOL bds = {boot};
    return gBS->InstallProtocolInterface(&handle, &gEfiBdsArchProtocolGuid, EFI_NATIVE_INTERFACE, &bds);
}
