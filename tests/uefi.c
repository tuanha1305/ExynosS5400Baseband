// VM fixture. Exercise the pinned Mu driver without starting it or installing a GOP.
#include "gop.h"
#include "ranges.h"
// Internal linkage lets Clang discard the unused DXE entry and service calls.
static __typeof__(*(EFI_GRAPHICS_OUTPUT_PROTOCOL_QUERY_MODE)0) FrameBufferQueryMode;
static __typeof__(*(EFI_GRAPHICS_OUTPUT_PROTOCOL_SET_MODE)0) FrameBufferSetMode;
static __typeof__(*(EFI_GRAPHICS_OUTPUT_PROTOCOL_BLT)0) FrameBufferGopBlt;
static EFI_STATUS AllocateGopMemory(void);
static EFI_STATUS CreateFrameBufferConfig(EFI_PHYSICAL_ADDRESS);
static VOID FreeMemoryBuffers(void);
static EFI_STATUS EFIAPI RegisterFrameBuffer(EFI_HANDLE, EFI_SYSTEM_TABLE *);
#include "SimpleFb.c"

static EFI_GRAPHICS_OUTPUT_MODE_INFORMATION info;
static EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE mode;
static EFI_PHYSICAL_ADDRESS test_base;

EFI_STATUS EFIAPI LocateMemoryRegionByName(CHAR8 *name, EFI_MEMORY_REGION_DESCRIPTOR *region)
{
    (void)name;
    region->Address = test_base;
    return EFI_SUCCESS;
}

static EFI_STATUS exercise_ranges(EFI_BOOT_SERVICES *bs, UINTN pages)
{
    // The VM allocated ordinary loader pages. They must never count as reserved.
    if (inspect_map(bs, test_base, pages * EFI_PAGE_SIZE) != EFI_ACCESS_DENIED)
        return EFI_DEVICE_ERROR;
    if (!plausible_display_range(0x80000000, EFI_PAGE_SIZE) ||
        !plausible_display_range(0x880000000ULL, EFI_PAGE_SIZE) ||
        !plausible_display_range(0x9fffff000ULL, EFI_PAGE_SIZE) ||
        plausible_display_range(0x9fffff000ULL, EFI_PAGE_SIZE + 1) ||
        plausible_display_range(0xfffff000, EFI_PAGE_SIZE + 1) ||
        plausible_display_range(0x100000000ULL, EFI_PAGE_SIZE) ||
        plausible_display_range(0xea3ff000, EFI_PAGE_SIZE + 1) ||
        plausible_display_range(0xf6200000, EFI_PAGE_SIZE) ||
        !plausible_display_range(0xf87ff000, EFI_PAGE_SIZE) ||
        plausible_display_range(0xf87ff000, EFI_PAGE_SIZE + 1) ||
        plausible_display_range(0xf8bfffff, 1) ||
        !plausible_display_range(0xf8c00000, EFI_PAGE_SIZE) ||
        plausible_display_range(0xe0000000, EFI_PAGE_SIZE) ||
        plausible_display_range(MAX_UINT64 - 3, 4))
        return EFI_DEVICE_ERROR;

#ifdef STALLION_SEC_PT_BYTES
    // Exercise the widened exclusion without mapping any of these addresses.
    if (STALLION_SEC_PT_BYTES != 56ULL * 1024 * 1024 ||
        !plausible_display_range(0xdffff000, EFI_PAGE_SIZE) ||
        plausible_display_range(0xdffff000, EFI_PAGE_SIZE + 1) ||
        plausible_display_range(0xe0080000, EFI_PAGE_SIZE) ||
        plausible_display_range(0xe37fffff, 1) ||
        !plausible_display_range(0xe3800000, EFI_PAGE_SIZE))
        return EFI_DEVICE_ERROR;
#endif
    // UEFI descriptors can have a larger stride than the fields we consume.
    struct entry { EFI_MEMORY_DESCRIPTOR desc; UINT64 pad; };
    static struct entry table[2];
    table[0].desc.Type = EfiConventionalMemory;
    table[0].desc.PhysicalStart = test_base - EFI_PAGE_SIZE;
    table[0].desc.NumberOfPages = 1;
    table[1].desc.Type = EfiReservedMemoryType;
    table[1].desc.PhysicalStart = test_base;
    table[1].desc.NumberOfPages = pages;
    UINTN bytes = pages * EFI_PAGE_SIZE;
    if (check_reserved(table, sizeof(table), sizeof(*table), test_base, bytes) != EFI_SUCCESS ||
        check_reserved(table, sizeof(table), sizeof(*table), test_base, bytes + 1) != EFI_ACCESS_DENIED ||
        check_reserved(table, sizeof(table) - 1, sizeof(*table), test_base, bytes) != EFI_INVALID_PARAMETER ||
        check_reserved(table, sizeof(table), 0, test_base, bytes) != EFI_INVALID_PARAMETER ||
        check_reserved(table, sizeof(*table), sizeof(*table), test_base, bytes) != EFI_NOT_FOUND)
        return EFI_DEVICE_ERROR;
    table[0].desc.NumberOfPages++;
    return check_reserved(table, sizeof(table), sizeof(*table), test_base, bytes) == EFI_ACCESS_DENIED
           ? EFI_SUCCESS : EFI_DEVICE_ERROR;
}

static EFI_STATUS exercise(void)
{
    EFI_PHYSICAL_ADDRESS base;
    UINT32 width, height, depth;
    if (GetFrameBufferInfos(&base, &width, &height, &depth) != EFI_SUCCESS || base != test_base ||
        width != 1080 || height != 2424 || depth != 32)
        return EFI_DEVICE_ERROR;
    mFrameBuffer.Mode = &mode;
    mode.Info = &info;
    if (SetFrameBufferModeDetails(base, width, height, depth) != EFI_SUCCESS ||
        mode.FrameBufferSize != 1080 * 2424 * 4 || check_display(&mode) != EFI_SUCCESS)
        return EFI_DEVICE_ERROR;

#define EXPECT(code) do { if (check_display(&mode) != (code)) return EFI_DEVICE_ERROR; } while (0)
    info.PixelsPerScanLine = 1088;
    EXPECT(EFI_BAD_BUFFER_SIZE);
    mode.FrameBufferSize = 1088 * 2424 * 4;
    EXPECT(EFI_SUCCESS);
    mode.FrameBufferSize--;
    EXPECT(EFI_BAD_BUFFER_SIZE);
    mode.FrameBufferSize++;
    info.PixelsPerScanLine = 1079;
    EXPECT(EFI_BAD_BUFFER_SIZE);
    info.PixelsPerScanLine = MAX_UINT32;
    EXPECT(EFI_BAD_BUFFER_SIZE);
    info.PixelsPerScanLine = 1088;
    mode.FrameBufferBase = MAX_UINT64 - 3;
    EXPECT(EFI_BAD_BUFFER_SIZE);
    mode.FrameBufferBase = 0;
    EXPECT(EFI_BAD_BUFFER_SIZE);
    mode.FrameBufferBase = base + 1;
    EXPECT(EFI_BAD_BUFFER_SIZE);
    mode.FrameBufferBase = base;
    for (UINT32 format = 0; format < PixelFormatMax; ++format) {
        info.PixelFormat = (EFI_GRAPHICS_PIXEL_FORMAT)format;
        EXPECT(format == PixelBlueGreenRedReserved8BitPerColor ? EFI_SUCCESS : EFI_UNSUPPORTED);
    }
    info.PixelFormat = PixelBlueGreenRedReserved8BitPerColor;
    info.HorizontalResolution = 1344;
    info.VerticalResolution = 2992;
    EXPECT(EFI_UNSUPPORTED);
    mode.Mode = 1;
    EXPECT(EFI_NOT_READY);
    mode.Mode = 0;
    mode.SizeOfInfo--;
    EXPECT(EFI_NOT_READY);
    mode.Info = NULL;
    EXPECT(EFI_NOT_READY);
    return EFI_SUCCESS;
}

EFI_STATUS EFIAPI efi_main(EFI_HANDLE image, EFI_SYSTEM_TABLE *st)
{
    (void)image;
    UINTN pages = EFI_SIZE_TO_PAGES(1088 * 2424 * 4);
    EFI_STATUS status = st->BootServices->AllocatePages(AllocateAnyPages, EfiLoaderData, pages, &test_base);
    if (!EFI_ERROR(status)) {
        status = exercise_ranges(st->BootServices, pages);
        if (status == EFI_SUCCESS)
            status = exercise();
        st->BootServices->FreePages(test_base, pages);
    }
    st->ConOut->OutputString(st->ConOut, EFI_ERROR(status) ? L"Stallion fixture FAIL\r\n" :
                            L"Stallion fixture PASS: Mu SimpleFb 1080x2424, stride, DRAM and EFI reservations\r\n");
    return status;
}
