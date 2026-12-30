// The first driver loads before any CPU architectural protocol is available.
// Keep heap data execute-never and switch relocated code from RW/XN to RO/X.
#include <PiDxe.h>
#include <IndustryStandard/PeImage.h>
#include <Library/ArmMmuLib.h>
#include <Library/BaseMemoryLib.h>
#include <Library/PeCoffLib.h>
#include <Library/PeCoffExtraActionLib.h>

static void fail(void)
{
    const char *s = "invalid FV driver mapping\n";
    while (*s)
        *(volatile UINT32 *)0x09000000 = *s++;
    for (;;) __asm__ volatile("wfe");
}

static void map_text(PE_COFF_LOADER_IMAGE_CONTEXT *ctx)
{
    UINTN base = ctx->ImageAddress;
    UINTN offset = ctx->PeCoffHeaderOffset;
    UINTN size = ctx->ImageSize;
    if (base < 0x44000000 || base >= VM_HEAP_LIMIT || size > VM_HEAP_LIMIT - base ||
        (base & EFI_PAGE_MASK) || offset > size || size - offset < sizeof(EFI_IMAGE_NT_HEADERS64))
        fail();
    EFI_IMAGE_NT_HEADERS64 *nt = (VOID *)(base + offset);
    UINTN count = nt->FileHeader.NumberOfSections;
    if (nt->Signature != EFI_IMAGE_NT_SIGNATURE || nt->OptionalHeader.SectionAlignment != EFI_PAGE_SIZE ||
        nt->FileHeader.SizeOfOptionalHeader != sizeof(nt->OptionalHeader) || !count ||
        count > (size - offset - sizeof(*nt)) / sizeof(EFI_IMAGE_SECTION_HEADER))
        fail();

    EFI_IMAGE_SECTION_HEADER *text = (VOID *)(nt + 1);
    UINTN start = text->VirtualAddress;
    UINTN bytes = text->Misc.VirtualSize;
    UINT32 permissions = EFI_IMAGE_SCN_MEM_EXECUTE | EFI_IMAGE_SCN_MEM_READ | EFI_IMAGE_SCN_MEM_WRITE;
    if (CompareMem(text->Name, ".text", 6) ||
        (text->Characteristics & permissions) != (EFI_IMAGE_SCN_MEM_EXECUTE | EFI_IMAGE_SCN_MEM_READ) ||
        start < offset + sizeof(*nt) + count * sizeof(*text) || (start & EFI_PAGE_MASK) ||
        start > size || !bytes || bytes > size - start ||
        ctx->EntryPoint < base + start || ctx->EntryPoint >= base + start + bytes)
        fail();
    UINTN length = ALIGN_VALUE(bytes, EFI_PAGE_SIZE);
    if (length > size - start)
        fail();
    for (UINTN i = 1; i < count; ++i)
        if (text[i].VirtualAddress < start + length ||
            (text[i].Characteristics & EFI_IMAGE_SCN_MEM_EXECUTE))
            fail();
    if (EFI_ERROR(ArmSetMemoryAttributes(base + start, length, EFI_MEMORY_RO, EFI_MEMORY_RO | EFI_MEMORY_XP)))
        fail();
    // The VM heap is below 4 GiB. Remember only a successfully mapped range.
    ctx->Context = ((UINT64)(base + start) << 32) | length;
}

VOID EFIAPI PeCoffLoaderRelocateImageExtraAction(PE_COFF_LOADER_IMAGE_CONTEXT *ctx)
{
    if (ctx->ImageAddress != 0x42080000) // SEC already mapped the core.
        map_text(ctx);
}

VOID EFIAPI PeCoffLoaderUnloadImageExtraAction(PE_COFF_LOADER_IMAGE_CONTEXT *ctx)
{
    // DXE also calls this on failed LoadImage, before the relocation hook.
    if (!ctx->Context) return;
    UINTN address = ctx->Context >> 32;
    UINTN length = (UINT32)ctx->Context;
    if (address < 0x44000000 || address >= VM_HEAP_LIMIT || !length ||
        length > VM_HEAP_LIMIT - address || ((address | length) & EFI_PAGE_MASK) ||
        EFI_ERROR(ArmSetMemoryAttributes(address, length, EFI_MEMORY_XP, EFI_MEMORY_RO | EFI_MEMORY_XP)))
        fail();
    ctx->Context = 0;
}
