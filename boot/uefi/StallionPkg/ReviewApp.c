// Never call SetMode, write the framebuffer, start a driver or exit Boot Services.
#include <Library/BaseMemoryLib.h>
#include <libfdt.h>
#include "Review.h"
#include "Display.h"
#include "gop.h"
#include "ranges.h"

EFI_STATUS EFIAPI StallionReview(EFI_HANDLE image, EFI_SYSTEM_TABLE *st)
{
    EFI_SIMPLE_TEXT_OUTPUT_PROTOCOL *out = st->ConOut;
    EFI_BOOT_SERVICES *bs = st->BootServices;
    if (!out || !bs) return EFI_NOT_READY;
    const VOID *dt = NULL;
    for (UINTN i = 0; i < st->NumberOfTableEntries; ++i) {
        EFI_CONFIGURATION_TABLE *t = st->ConfigurationTable + i;
        if (CompareGuid(&t->VendorGuid, &gFdtTableGuid)) {
            if (dt || !t->VendorTable) return EFI_INVALID_PARAMETER;
            dt = t->VendorTable;
        }
    }
    if (!dt || ((UINTN)dt & 7) || fdt_check_header(dt)) {
        out->OutputString(out, L"Stallion review: no valid EFI DTB\r\n");
        return EFI_NOT_FOUND;
    }
    struct boot_fdt s;
    unsigned issues = review_stallion(dt, fdt_totalsize(dt), &s);
    if (issues & (BAD_DTB | BAD_BOARD)) {
        out->OutputString(out, L"Stallion review: incompatible DTB\r\n");
        return EFI_UNSUPPORTED;
    }
    if (issues & BAD_GIC) out->OutputString(out, L"GICv3 mismatch\r\n");
    if (issues & BAD_UART) out->OutputString(out, L"UART mismatch\r\n");
    if (issues & BAD_TIMER) out->OutputString(out, L"Timer mismatch\r\n");
    if (issues & INCOMPLETE_RAM) out->OutputString(out, L"RAM incomplete\r\n");
    if (issues & INCOMPLETE_EXCLUSIONS) out->OutputString(out, L"Reservations incomplete\r\n");
    if (issues & NO_SCANOUT) out->OutputString(out, L"No confirmed framebuffer description\r\n");
    if (issues) return EFI_NOT_READY;

    EFI_GRAPHICS_OUTPUT_PROTOCOL *gop = NULL;
    EFI_STATUS status = bs->LocateProtocol(&gEfiGraphicsOutputProtocolGuid, NULL, (VOID **)&gop);
    if (EFI_ERROR(status) || !gop || EFI_ERROR(check_display(gop->Mode))) return EFI_NOT_READY;
    EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE *m = gop->Mode;
    if (m->FrameBufferBase != s.framebuffer.base || m->FrameBufferSize != s.framebuffer.size ||
        m->Info->PixelsPerScanLine != s.stride / 4 ||
        !plausible_display_range(m->FrameBufferBase, m->FrameBufferSize))
        return EFI_ACCESS_DENIED;
    status = inspect_map(bs, m->FrameBufferBase, m->FrameBufferSize);
    if (!EFI_ERROR(status)) out->OutputString(out, L"Stallion metadata consistent. Scanout untested.\r\n");
    return status;
}
