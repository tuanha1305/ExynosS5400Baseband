// ARM64 QEMU only. Retain the active identity map for the post-exit probe.
#include <PiDxe.h>
#include <Library/BaseMemoryLib.h>
#include <Protocol/SimpleFileSystem.h>
#include "LoaderMap.h"
#ifndef STALLION_QEMU_XNU
#include "LoaderData.h"

#define ARGS_PA (VIRT_WINDOW + 0x10000)
#define TREE_PA (VIRT_WINDOW + 0x20000)
#define STACK_TOP (VIRT_WINDOW + 0x400000)
#define VIRTUAL_BASE 0xffffff8000000000ULL

_Static_assert(sizeof(loader_args) == 0x480, "wrong boot_args ABI");
_Static_assert(sizeof(loader_tree) <= 0x200000 - 0x20000, "tree overlaps image slot");

#ifdef STALLION_QEMU_PAYLOAD
#include "Payload.h"
#endif

#endif

static HANDOFF state;
void ShowHandoff(void);

static void serial(const char *p)
{
    while (*p) *(volatile UINT32 *)0x09000000 = *p++;
}

static _Noreturn void stop(const char *message)
{
    serial(message);
    for (;;) __asm__ volatile("wfe");
}

static VOID EFIAPI on_exit(EFI_EVENT event, VOID *context)
{
    ++state.exits;
}

#ifdef STALLION_QEMU_XNU
#include "Kernel.h"
#else
// A fresh stack and the physical boot_args pointer in x0. No firmware calls.
static _Noreturn void probe(const volatile UINT8 *args, const HANDOFF *h)
{
    UINTN sp, daif;
    __asm__ volatile("mov %0, sp; mrs %1, daif" : "=r"(sp), "=r"(daif));
    if ((UINTN)args != ARGS_PA || h != &state || sp > STACK_TOP || sp < STACK_TOP - 0x8000 ||
        (sp & 15) || !(daif & BIT7) || h->exits != 1 || !valid_map(h))
        stop("Invalid post-exit state\n");
    const volatile UINT64 *words = (const volatile UINT64 *)args;
    if (*(const volatile UINT32 *)args != 0x00020002 || words[1] != VIRTUAL_BASE ||
        words[2] != VIRT_WINDOW || words[3] != VIRT_WINDOW_SIZE || words[4] != STACK_TOP ||
        words[12] != VIRTUAL_BASE + (TREE_PA - VIRT_WINDOW) ||
        *(const volatile UINT32 *)(args + 104) != sizeof(loader_tree) ||
        words[sizeof(loader_args) / 8 - 1] != VIRT_WINDOW_SIZE)
        stop("Invalid ARM64 boot_args\n");
    const volatile UINT8 *tree = (const volatile UINT8 *)(UINTN)(words[12] - words[1] + words[2]);
    for (UINTN i = 0; i < sizeof(loader_tree); ++i)
        if (tree[i] != loader_tree[i]) stop("Invalid Stallion ADT\n");
    serial("ARM64 boot_args and Stallion ADT verified\n");
#ifdef STALLION_QEMU_PAYLOAD
    serial("Entering Mach-O payload\n");
    enter_payload();
#else
    ShowHandoff();
    stop("Post-exit handoff verified\n");
#endif
}

static _Noreturn void transfer(void)
{
    __asm__ volatile("msr daifset, #15\n"
                     "mov x0, %0\n"
                     "mov x1, %1\n"
                     "mov sp, %2\n"
                     "br %3"
                     :: "r"(ARGS_PA), "r"(&state), "r"(STACK_TOP), "r"(probe)
                     : "x0", "x1", "memory");
    __builtin_unreachable();
}

#endif

// The retry fixture changes the key through a real allocation on the first pass.
static EFI_STATUS retry_fixture(EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs, BOOLEAN *retry)
{
    EFI_FILE_PROTOCOL *root, *flag;
    EFI_STATUS status = fs->OpenVolume(fs, &root);
    if (EFI_ERROR(status)) return status;
    status = root->Open(root, &flag, L"\\STALE.KEY", EFI_FILE_MODE_READ, 0);
    root->Close(root);
    *retry = !EFI_ERROR(status);
    if (*retry) flag->Close(flag);
    return status == EFI_NOT_FOUND ? EFI_SUCCESS : status;
}

EFI_STATUS RunLoader(EFI_HANDLE handle, EFI_SYSTEM_TABLE *st, EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs)
{
    EFI_BOOT_SERVICES *bs = st->BootServices;
    BOOLEAN retry;
    EFI_STATUS status = retry_fixture(fs, &retry);
    if (EFI_ERROR(status)) return status;
#ifdef STALLION_QEMU_PAYLOAD
    if (!read_payload(fs)) stop("Mach-O payload rejected\n");
    serial("ARM64 Mach-O read from FAT\n");
#endif
    EFI_EVENT event;
    status = bs->CreateEvent(EVT_SIGNAL_EXIT_BOOT_SERVICES, TPL_NOTIFY, on_exit, NULL, &event);
    if (EFI_ERROR(status)) return status;

    status = bs->GetMemoryMap(&state.size, NULL, &state.key, &state.stride, &state.version);
    if (status != EFI_BUFFER_TOO_SMALL || state.size > 0x10000 ||
        state.stride < sizeof(EFI_MEMORY_DESCRIPTOR) || state.stride > 4096)
        stop("Invalid map sizing\n");
    UINTN pages = EFI_SIZE_TO_PAGES(state.size + 16 * state.stride);
    EFI_PHYSICAL_ADDRESS address = 0;
    status = bs->AllocatePages(AllocateAnyPages, EfiLoaderData, pages, &address);
    if (EFI_ERROR(status)) stop("Loader map allocation failed\n");
    state.map = (VOID *)(UINTN)address;

#if defined(STALLION_QEMU_PAYLOAD) || defined(STALLION_QEMU_XNU)
    BOOLEAN installed = FALSE;
#endif
    UINTN attempt = 0;
    while (attempt < 3) {
        state.size = EFI_PAGES_TO_SIZE(pages);
        status = bs->GetMemoryMap(&state.size, state.map, &state.key, &state.stride, &state.version);
        if (EFI_ERROR(status) || state.size > EFI_PAGES_TO_SIZE(pages) || !valid_map(&state))
            stop("Loader map rejected\n");
#ifdef STALLION_QEMU_XNU
        if (!installed) {
            if (!load_kernel(fs)) stop("XNU image rejected\n");
            installed = TRUE;
            serial("XNU segments and boot metadata installed\n");
            continue;
        }
#elif defined(STALLION_QEMU_PAYLOAD)
        if (!installed) {
            if (!install_payload()) stop("Mach-O mapping failed\n");
            installed = TRUE;
            serial("Mach-O segments installed\n");
            continue;
        }
#endif
        if (attempt++ == 0) {
#ifndef STALLION_QEMU_XNU
            CopyMem((VOID *)(UINTN)ARGS_PA, loader_args, sizeof(loader_args));
            CopyMem((VOID *)(UINTN)TREE_PA, loader_tree, sizeof(loader_tree));
#endif
            serial("Loader memory map verified\n");
            if (retry) {
                EFI_PHYSICAL_ADDRESS extra = 0;
                if (EFI_ERROR(bs->AllocatePages(AllocateAnyPages, EfiLoaderData, 1, &extra)))
                    stop("Retry allocation failed\n");
            }
        }
        status = bs->ExitBootServices(handle, state.key);
        if (status == EFI_SUCCESS) {
            if (st->BootServices || state.exits != 1)
                stop("Exit event missing\n");
            serial("ExitBootServices complete\n");
            transfer();
        }
        if (status != EFI_INVALID_PARAMETER) break;
        serial("Refreshing stale map key\n");
    }
    stop("ExitBootServices failed\n");
}
