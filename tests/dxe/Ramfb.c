// Single-mode GOP for QEMU virt's DMA-coherent fw_cfg and ramfb.
#include <PiDxe.h>
#include <Library/BaseLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/FrameBufferBltLib.h>
#include <Library/IoLib.h>
#include <Library/UefiBootServicesTableLib.h>
#include <Protocol/DevicePath.h>
#include "Virt.h"

#define FW_CFG_FILE_DIR 0x19
#define DMA_SELECT 8
#define DMA_WRITE 16

_Static_assert(VIRT_PITCH >= VIRT_WIDTH * 4 && VIRT_PITCH % 4 == 0 &&
               VIRT_PITCH * VIRT_HEIGHT <= VIRT_FB_LENGTH, "invalid ramfb layout");

static EFI_GRAPHICS_OUTPUT_MODE_INFORMATION info = {
    0, VIRT_WIDTH, VIRT_HEIGHT, PixelBlueGreenRedReserved8BitPerColor, {0}, VIRT_PITCH / 4
};
static EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE mode = {
    1, 0, &info, sizeof(info), VIRT_FB, VIRT_PITCH * VIRT_HEIGHT
};
static FRAME_BUFFER_CONFIGURE *config;

static struct {
    VENDOR_DEVICE_PATH vendor;
    EFI_DEVICE_PATH_PROTOCOL end;
} path = {
    {{HARDWARE_DEVICE_PATH, HW_VENDOR_DP, {sizeof(VENDOR_DEVICE_PATH), 0}},
     {0xc1bdfccf, 0xf570, 0x42a2, {0xb8, 0x61, 0x35, 0x8d, 0x08, 0xc7, 0x74, 0xbb}}},
    {END_DEVICE_PATH_TYPE, END_ENTIRE_DEVICE_PATH_SUBTYPE, {sizeof(EFI_DEVICE_PATH_PROTOCOL), 0}}
};

static void read_bytes(VOID *out, UINTN n)
{
    for (UINTN i = 0; i < n; ++i)
        ((UINT8 *)out)[i] = MmioRead8(VIRT_FW_CFG);
}

static EFI_STATUS connect_ramfb(void)
{
    UINT32 count;
    struct { UINT32 size; UINT16 key, reserved; CHAR8 name[56]; } file;
    MmioWrite16(VIRT_FW_CFG + 8, SwapBytes16(FW_CFG_FILE_DIR));
    read_bytes(&count, sizeof(count));
    count = SwapBytes32(count);
    if (count > 4096)
        return EFI_DEVICE_ERROR;
    for (UINT32 i = 0; i < count; ++i) {
        read_bytes(&file, sizeof(file));
        if (CompareMem(file.name, "etc/ramfb", sizeof("etc/ramfb")))
            continue;
        // fw_cfg wire format is big endian. Use static storage for the DMA
        // buffers, including in the timeout case.
        static UINT32 fb[7];
        static volatile struct { UINT32 control, length; UINT64 address; } dma;
        if (SwapBytes32(file.size) != sizeof(fb))
            return EFI_BAD_BUFFER_SIZE;
        fb[0] = 0;
        fb[1] = SwapBytes32(VIRT_FB);
        fb[2] = SwapBytes32(0x34325258); // DRM_FORMAT_XRGB8888
        fb[3] = 0;
        fb[4] = SwapBytes32(VIRT_WIDTH);
        fb[5] = SwapBytes32(VIRT_HEIGHT);
        fb[6] = SwapBytes32(VIRT_PITCH);
        dma.address = SwapBytes64((UINTN)fb);
        dma.length = SwapBytes32(sizeof(fb));
        dma.control = SwapBytes32(((UINT32)SwapBytes16(file.key) << 16) | DMA_SELECT | DMA_WRITE);
        MemoryFence();
        MmioWrite64(VIRT_FW_CFG + 16, SwapBytes64((UINTN)&dma));
        for (UINTN retry = 0; retry < 100000; ++retry) {
            UINT32 control = SwapBytes32(dma.control);
            if (control == 0) return EFI_SUCCESS;
            if (control & 1) return EFI_DEVICE_ERROR;
        }
        return EFI_TIMEOUT;
    }
    return EFI_NOT_FOUND;
}

static EFI_STATUS EFIAPI query(EFI_GRAPHICS_OUTPUT_PROTOCOL *gop, UINT32 number, UINTN *size,
                               EFI_GRAPHICS_OUTPUT_MODE_INFORMATION **out)
{
    if (!gop || !out || !size || number != 0) return EFI_INVALID_PARAMETER;
    EFI_STATUS status = gBS->AllocatePool(EfiBootServicesData, sizeof(info), (VOID **)out);
    if (!EFI_ERROR(status)) {
        *size = sizeof(info);
        **out = info;
    }
    return status;
}

static EFI_STATUS EFIAPI set_mode(EFI_GRAPHICS_OUTPUT_PROTOCOL *gop, UINT32 number)
{
    if (!gop) return EFI_INVALID_PARAMETER;
    if (number != 0) return EFI_UNSUPPORTED;
    ZeroMem((VOID *)(UINTN)VIRT_FB, mode.FrameBufferSize);
    return EFI_SUCCESS;
}

static EFI_STATUS EFIAPI blt(EFI_GRAPHICS_OUTPUT_PROTOCOL *gop, EFI_GRAPHICS_OUTPUT_BLT_PIXEL *buffer,
                             EFI_GRAPHICS_OUTPUT_BLT_OPERATION op, UINTN sx, UINTN sy, UINTN dx,
                             UINTN dy, UINTN width, UINTN height, UINTN delta)
{
    if (!gop || !width || !height || op >= EfiGraphicsOutputBltOperationMax ||
        (!buffer && op != EfiBltVideoToVideo))
        return EFI_INVALID_PARAMETER;
    if (width > VIRT_WIDTH || height > VIRT_HEIGHT)
        return EFI_INVALID_PARAMETER;
    if ((op == EfiBltVideoToBltBuffer || op == EfiBltVideoToVideo) &&
        (sx > VIRT_WIDTH - width || sy > VIRT_HEIGHT - height))
        return EFI_INVALID_PARAMETER;
    if (op != EfiBltVideoToBltBuffer && (dx > VIRT_WIDTH - width || dy > VIRT_HEIGHT - height))
        return EFI_INVALID_PARAMETER;
    return FrameBufferBlt(config, buffer, op, sx, sy, dx, dy, width, height, delta);
}

EFI_STATUS EFIAPI RamfbEntry(EFI_HANDLE handle, EFI_SYSTEM_TABLE *st)
{
    static EFI_GRAPHICS_OUTPUT_PROTOCOL gop = {query, set_mode, blt, &mode};
    EFI_HANDLE device = NULL;
    EFI_BOOT_SERVICES *bs = st->BootServices;
    UINTN size = 0;
    VOID *base = (VOID *)(UINTN)VIRT_FB;
    if (FrameBufferBltConfigure(base, &info, NULL, &size) != RETURN_BUFFER_TOO_SMALL)
        return EFI_DEVICE_ERROR;
    EFI_STATUS status = bs->AllocatePool(EfiBootServicesData, size, (VOID **)&config);
    if (EFI_ERROR(status)) return status;
    status = FrameBufferBltConfigure(base, &info, config, &size);
    if (!EFI_ERROR(status)) status = set_mode(&gop, 0);
    if (!EFI_ERROR(status)) status = connect_ramfb();
    if (!EFI_ERROR(status))
        status = bs->InstallMultipleProtocolInterfaces(&device, &gEfiDevicePathProtocolGuid, &path,
                                                     &gEfiGraphicsOutputProtocolGuid, &gop, NULL);
    if (EFI_ERROR(status)) {
        bs->FreePool(config);
        const char *s = status == EFI_NOT_FOUND ? "ramfb unavailable\n" : "ramfb init failed\n";
        while (*s) *(volatile UINT32 *)0x09000000 = *s++;
    }
    return status;
}
