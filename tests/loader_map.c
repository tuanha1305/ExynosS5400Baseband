// Native test of the same identity-mapped descriptor walk as the EFI loader.
#include "dxe/LoaderMap.h"
#include <assert.h>
#ifdef STALLION_QEMU_XNU
#include "dxe/BootVideo.h"

static void check_video(void)
{
    EFI_GRAPHICS_OUTPUT_MODE_INFORMATION info = {
        0, 1080, 2424, PixelBlueGreenRedReserved8BitPerColor, {0}, 1088
    };
    EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE mode = {1, 0, &info, sizeof(info), VIRT_FB, 4352 * 2424};
    UINT64 args[6] = {0};
    assert(capture_boot_video(&mode, args));
    assert(args[0] == VIRT_FB && !args[1] && args[2] == 4352 && args[3] == 1080 &&
           args[4] == 2424 && args[5] == 32);
    args[0] = 0;
    assert(!capture_boot_video(NULL, args));
#define REJECT(field, value) do { \
        __typeof__(field) old = (field); \
        (field) = (value); \
        assert(!capture_boot_video(&mode, args) && !args[0]); \
        (field) = old; \
    } while (0)
    REJECT(mode.Info, NULL);
    REJECT(mode.Mode, 1);
    REJECT(mode.SizeOfInfo, sizeof(info) - 1);
    REJECT(mode.FrameBufferBase, VIRT_WINDOW);
    REJECT(mode.FrameBufferSize, 4352 * 2424 - 1);
    REJECT(info.HorizontalResolution, 1344);
    REJECT(info.VerticalResolution, 2992);
    REJECT(info.PixelFormat, PixelRedGreenBlueReserved8BitPerColor);
    REJECT(info.PixelsPerScanLine, 1080);
    REJECT(info.PixelsPerScanLine, 1088 + (1U << 30));
#undef REJECT
}
#endif

typedef struct {
    EFI_MEMORY_DESCRIPTOR descriptor;
    UINT64 padding;
} SLOT;

int main(void)
{
    static _Alignas(4096) SLOT slots[4];
    EFI_MEMORY_DESCRIPTOR *window = &slots[1].descriptor;
    slots[0].descriptor = (EFI_MEMORY_DESCRIPTOR){
        .Type = EfiLoaderData, .PhysicalStart = (UINTN)slots, .NumberOfPages = 1
    };
    *window = (EFI_MEMORY_DESCRIPTOR){
        .Type = EfiLoaderData, .PhysicalStart = VIRT_WINDOW,
        .NumberOfPages = VIRT_WINDOW_SIZE / EFI_PAGE_SIZE
    };
    HANDOFF h = {.map = &slots[0].descriptor, .size = 2 * sizeof(SLOT),
                 .stride = sizeof(SLOT), .version = EFI_MEMORY_DESCRIPTOR_VERSION};
#ifdef STALLION_QEMU_XNU
    check_video();
    assert(!valid_map(&h));
    EFI_MEMORY_DESCRIPTOR *display = &slots[2].descriptor;
    *display = (EFI_MEMORY_DESCRIPTOR){
        .Type = EfiReservedMemoryType, .PhysicalStart = VIRT_FB,
        .NumberOfPages = VIRT_FB_LENGTH / EFI_PAGE_SIZE
    };
    h.size += sizeof(SLOT);
    assert(valid_map(&h));
    display->NumberOfPages--;
    assert(!valid_map(&h));
    display->NumberOfPages++;
    display->Type = EfiConventionalMemory;
    assert(!valid_map(&h));
    display->Type = EfiReservedMemoryType;
    display->Attribute = EFI_MEMORY_RUNTIME;
    assert(!valid_map(&h));
    display->Attribute = 0;
    slots[3].descriptor = *display;
    h.size += sizeof(SLOT);
    assert(!valid_map(&h));
    h.size -= sizeof(SLOT);
#endif
    assert(valid_map(&h));
    h.version++;
    assert(!valid_map(&h));
    h.version--;
    h.stride = 0;
    assert(!valid_map(&h));
    h.stride = sizeof(SLOT);
    h.size--;
    assert(!valid_map(&h));
    h.size++;
    slots[0].descriptor.Type = EfiBootServicesData;
    assert(!valid_map(&h));
    slots[0].descriptor.Type = EfiLoaderData;
    window->Type = EfiConventionalMemory;
    assert(!valid_map(&h));
    window->Type = EfiLoaderData;
    window->Attribute = EFI_MEMORY_RUNTIME;
    assert(!valid_map(&h));
    window->Attribute = 0;
    window->NumberOfPages--;
    assert(!valid_map(&h));
    window->NumberOfPages++;
    EFI_MEMORY_DESCRIPTOR *extra = &slots[h.size / sizeof(SLOT)].descriptor;
    h.size += sizeof(SLOT);
    *extra = *window;
    assert(!valid_map(&h));
    extra->PhysicalStart = VIRT_WINDOW - EFI_PAGE_SIZE;
    extra->NumberOfPages = 2;
    assert(!valid_map(&h));
    extra->NumberOfPages = 1;
    assert(valid_map(&h));
    extra->PhysicalStart = MAX_UINT64 - EFI_PAGE_MASK;
    assert(!valid_map(&h));
    return 0;
}
