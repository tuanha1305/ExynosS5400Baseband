// Native test of the same identity-mapped descriptor walk as the EFI loader.
#include "dxe/LoaderMap.h"
#include <assert.h>

typedef struct {
    EFI_MEMORY_DESCRIPTOR descriptor;
    UINT64 padding;
} SLOT;

int main(void)
{
    static _Alignas(4096) SLOT slots[3];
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
    h.size = sizeof(slots);
    slots[2].descriptor = *window;
    assert(!valid_map(&h));
    slots[2].descriptor.PhysicalStart = VIRT_WINDOW - EFI_PAGE_SIZE;
    slots[2].descriptor.NumberOfPages = 2;
    assert(!valid_map(&h));
    slots[2].descriptor.NumberOfPages = 1;
    assert(valid_map(&h));
    slots[2].descriptor.PhysicalStart = MAX_UINT64 - EFI_PAGE_MASK;
    assert(!valid_map(&h));
    return 0;
}
