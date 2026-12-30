#include "gop.h"
#include "ranges.h"

static EFI_GUID gop_guid = EFI_GRAPHICS_OUTPUT_PROTOCOL_GUID;

static void number(EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *out, UINT64 value, UINTN radix)
{
    CHAR16 digits[21];
    CHAR16 *end = digits + 20;
    *end = 0;
    do {
        *--end = L"0123456789abcdef"[value % radix];
        value /= radix;
    } while (value);
    out->OutputString(out, end);
}

static EFI_STATUS find_gop(EFI_SYSTEM_TABLE *st, EFI_GRAPHICS_OUTPUT_PROTOCOL **gop)
{
    EFI_BOOT_SERVICES *bs = st->BootServices;
    if (st->ConsoleOutHandle &&
        bs->HandleProtocol(st->ConsoleOutHandle, &gop_guid, (VOID **)gop) == EFI_SUCCESS)
        return EFI_SUCCESS;

    // A serial or multiplexed console may have a separate display handle.
    EFI_HANDLE *handles = NULL;
    UINTN count = 0;
    EFI_STATUS status = bs->LocateHandleBuffer(ByProtocol, &gop_guid, NULL, &count, &handles);
    if (EFI_ERROR(status))
        return status;
    status = count == 1 ? bs->HandleProtocol(handles[0], &gop_guid, (VOID **)gop)
                        : EFI_UNSUPPORTED;
    bs->FreePool(handles);
    return status;
}

EFI_STATUS EFIAPI efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *st)
{
    (void)image;
    EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *out = st->ConOut;
    if (!out || !st->BootServices)
        return EFI_NOT_READY;
    EFI_GRAPHICS_OUTPUT_PROTOCOL *gop = NULL;
    EFI_STATUS status = find_gop(st, &gop);
    out->OutputString(out, L"Stallion GOP ");
    if (EFI_ERROR(status) || !gop) {
        out->OutputString(out, L"unavailable or ambiguous\r\n");
        return EFI_ERROR(status) ? status : EFI_NOT_FOUND;
    }

    const EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE *mode = gop->Mode;
    status = check_display(mode);
    if (status == EFI_NOT_READY) {
        out->OutputString(out, L"incomplete mode\r\n");
        return status;
    }
    const EFI_GRAPHICS_OUTPUT_MODE_INFORMATION *info = mode->Info;
    number(out, info->HorizontalResolution, 10);
    out->OutputString(out, L"x");
    number(out, info->VerticalResolution, 10);
    out->OutputString(out, L" stride-px=");
    number(out, info->PixelsPerScanLine, 10);
    out->OutputString(out, L" format=");
    number(out, info->PixelFormat, 10);
    out->OutputString(out, L"\r\nbase=0x");
    number(out, mode->FrameBufferBase, 16);
    out->OutputString(out, L" bytes=");
    number(out, mode->FrameBufferSize, 10);
    out->OutputString(out, status == EFI_SUCCESS ? L" MODE MATCH\r\n" :
                           status == EFI_UNSUPPORTED ? L" UNSUPPORTED\r\n" : L" INVALID RANGE\r\n");
    if (status != EFI_SUCCESS)
        return status;
    if (!plausible_display_range(mode->FrameBufferBase, mode->FrameBufferSize)) {
        out->OutputString(out, L"Outside Stallion DRAM or overlaps a fixed reservation\r\n");
        return EFI_ACCESS_DENIED;
    }
    status = inspect_map(st->BootServices, mode->FrameBufferBase, mode->FrameBufferSize);
    out->OutputString(out, status == EFI_SUCCESS ? L"UEFI reserved, scanout unverified\r\n" :
                                                  L"No confirmed UEFI reservation\r\n");
    return status;
}
