#pragma once
#include <Protocol/GraphicsOutput.h>
#include "Virt.h"

// Only the dedicated VM reservation may become XNU's console. Use the actual
// GOP stride, including the eight hidden pixels at the end of every row.
static BOOLEAN capture_boot_video(const EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE *mode, UINT64 *video)
{
    if (!mode || mode->MaxMode != 1 || mode->Mode || !mode->Info ||
        mode->SizeOfInfo < sizeof(*mode->Info) || mode->FrameBufferBase != VIRT_FB ||
        mode->FrameBufferSize != VIRT_PITCH * VIRT_HEIGHT ||
        mode->FrameBufferSize > VIRT_FB_LENGTH)
        return FALSE;
    const EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info = mode->Info;
    if (info->Version || info->PixelFormat != PixelBlueGreenRedReserved8BitPerColor ||
        info->HorizontalResolution != VIRT_WIDTH || info->VerticalResolution != VIRT_HEIGHT ||
        info->PixelsPerScanLine != VIRT_PITCH / 4)
        return FALSE;
    video[0] = mode->FrameBufferBase;
    video[1] = 0; // PE_create_console selects text mode for the verbose VM
    video[2] = (UINT64)info->PixelsPerScanLine * 4;
    video[3] = info->HorizontalResolution;
    video[4] = info->VerticalResolution;
    video[5] = 32; // depth, no rotation, scale 1
    return TRUE;
}
