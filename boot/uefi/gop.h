#pragma once
#include <Uefi.h>
#include <Protocol/GraphicsOutput.h>

// Never dereference the physical address. GOP only describes the active mode.
static EFI_STATUS check_display(const EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE *mode)
{
    if (!mode || !mode->Info || mode->SizeOfInfo < sizeof(*mode->Info) ||
        mode->Mode >= mode->MaxMode)
        return EFI_NOT_READY;

    const EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info = mode->Info;
    if (info->Version != 0 || info->HorizontalResolution != STALLION_WIDTH ||
        info->VerticalResolution != STALLION_HEIGHT ||
        info->PixelFormat != PixelBlueGreenRedReserved8BitPerColor)
        return EFI_UNSUPPORTED;

    // Bound the byte pitch to UINT32 before multiplying by the fixed height.
    if (info->PixelsPerScanLine < STALLION_WIDTH || info->PixelsPerScanLine > MAX_UINT32 / 4)
        return EFI_BAD_BUFFER_SIZE;
    UINT64 bytes = (UINT64)info->PixelsPerScanLine * 4 * STALLION_HEIGHT;
    if (!mode->FrameBufferBase || (mode->FrameBufferBase & 3) ||
        mode->FrameBufferSize < bytes || mode->FrameBufferSize > MAX_UINT64 - mode->FrameBufferBase)
        return EFI_BAD_BUFFER_SIZE;
    return EFI_SUCCESS;
}
