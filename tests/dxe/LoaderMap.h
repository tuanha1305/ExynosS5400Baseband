#pragma once
#include <PiDxe.h>
#include "Virt.h"

typedef struct {
    EFI_MEMORY_DESCRIPTOR *map;
    UINTN size;
    UINTN stride;
    UINTN key;
    UINT32 version;
    volatile UINT32 exits;
} HANDOFF;

// Require one non-runtime loader allocation covering each live range. Mu may
// pad descriptors, so walk by the returned stride, including after exit.
static BOOLEAN valid_map(const HANDOFF *h)
{
    UINTN map = (UINTN)h->map;
    if (h->version != EFI_MEMORY_DESCRIPTOR_VERSION || !map || (map & 7) ||
        h->stride < sizeof(EFI_MEMORY_DESCRIPTOR) || (h->stride & 7) ||
        !h->size || h->size % h->stride || h->size > MAX_UINTN - map ||
        (map < VIRT_WINDOW + VIRT_WINDOW_SIZE && map + h->size > VIRT_WINDOW))
        return FALSE;

    UINTN windows = 0, buffers = 0;
#ifdef STALLION_QEMU_XNU
    UINTN displays = 0;
#endif
    for (UINTN offset = 0; offset < h->size; offset += h->stride) {
        const EFI_MEMORY_DESCRIPTOR *d = (const VOID *)(map + offset);
        UINT64 start = d->PhysicalStart;
        if (!d->NumberOfPages || (start & EFI_PAGE_MASK) ||
            d->NumberOfPages > ((MAX_UINT64 - start) >> EFI_PAGE_SHIFT))
            return FALSE;
        UINT64 end = start + (d->NumberOfPages << EFI_PAGE_SHIFT);
#ifdef STALLION_QEMU_XNU
        if (start < VIRT_FB + VIRT_FB_LENGTH && end > VIRT_FB) {
            if (d->Type != EfiReservedMemoryType || (d->Attribute & EFI_MEMORY_RUNTIME) ||
                start > VIRT_FB || end < VIRT_FB + VIRT_FB_LENGTH)
                return FALSE;
            ++displays;
        }
#endif
        BOOLEAN owned = d->Type == EfiLoaderData && !(d->Attribute & EFI_MEMORY_RUNTIME);
        if (start < map + h->size && end > map) {
            if (!owned || start > map || end < map + h->size) return FALSE;
            ++buffers;
        }
        if (start < VIRT_WINDOW + VIRT_WINDOW_SIZE && end > VIRT_WINDOW) {
            if (!owned || start != VIRT_WINDOW || end != VIRT_WINDOW + VIRT_WINDOW_SIZE)
                return FALSE;
            ++windows;
        }
    }
#ifdef STALLION_QEMU_XNU
    if (displays != 1) return FALSE;
#endif
    return windows == 1 && buffers == 1;
}
