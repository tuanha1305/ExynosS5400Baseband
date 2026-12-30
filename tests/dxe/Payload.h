#pragma once
// Only the fixed QEMU Mach-O fixture. The host supplies a trusted test disk.
#include <Library/ArmMmuLib.h>
#include <Library/CacheMaintenanceLib.h>

#define IMAGE_PA (VIRT_WINDOW + 0x200000)
#define IMAGE_VA (VIRTUAL_BASE + (IMAGE_PA - VIRT_WINDOW))
#define TEXT_SIZE (2 * EFI_PAGE_SIZE)
#define FILE_SIZE (TEXT_SIZE + 8)

typedef struct {
    UINT32 command, size;
    CHAR8 name[16];
    UINT64 address, memory, offset, length;
    UINT32 maximum, initial, sections, flags;
} SEGMENT64;

typedef struct {
    UINT32 magic, cpu, subtype, type, count, bytes, flags, reserved;
    SEGMENT64 text, data;
    UINT32 command, size, flavor, words;
    UINT64 registers[32], pc;
    UINT32 cpsr, padding;
} MACH64;

_Static_assert(sizeof(SEGMENT64) == 72 && sizeof(MACH64) == 464, "bad Mach-O layout");
_Static_assert(IMAGE_PA + TEXT_SIZE + EFI_PAGE_SIZE <= STACK_TOP - 0x8000, "stack overlap");

static union {
    MACH64 header;
    UINT8 bytes[FILE_SIZE + 1]; // One extra byte detects files larger than the fixture.
} payload;
static UINTN payload_entry;

static BOOLEAN segment(const SEGMENT64 *s, const CHAR8 *name, UINTN offset,
                       UINTN memory, UINTN length, UINT32 permissions)
{
    return s->command == 0x19 && s->size == sizeof(*s) && !CompareMem(s->name, name, 16) &&
           s->address == IMAGE_VA + offset && s->memory == memory &&
           s->offset == offset && s->length == length &&
           s->maximum == permissions && s->initial == permissions && !s->sections && !s->flags;
}

static BOOLEAN read_payload(EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs)
{
    EFI_FILE_PROTOCOL *root, *file;
    if (EFI_ERROR(fs->OpenVolume(fs, &root))) return FALSE;
    EFI_STATUS status = root->Open(root, &file, L"\\STALLION.MAC", EFI_FILE_MODE_READ, 0);
    root->Close(root);
    if (EFI_ERROR(status)) return FALSE;
    UINTN size = sizeof(payload.bytes);
    status = file->Read(file, &size, payload.bytes);
    file->Close(file);
    if (EFI_ERROR(status) || size != FILE_SIZE) return FALSE;

    static const CHAR8 text[16] = "__TEXT", data[16] = "__DATA";
    const MACH64 *h = &payload.header;
    if (h->magic != 0xfeedfacf || h->cpu != 0x100000c || h->subtype || h->type != 2 ||
        h->count != 3 || h->bytes != sizeof(*h) - 32 || h->flags != 1 || h->reserved ||
        !segment(&h->text, text, 0, TEXT_SIZE, TEXT_SIZE, 5) ||
        !segment(&h->data, data, TEXT_SIZE, EFI_PAGE_SIZE, 8, 3) ||
        h->command != 5 || h->size != 288 || h->flavor != 6 || h->words != 68 ||
        h->pc != IMAGE_VA + EFI_PAGE_SIZE || h->cpsr || h->padding)
        return FALSE;
    payload_entry = IMAGE_PA + (h->pc - IMAGE_VA);
    return TRUE;
}

// Run only after verifying ownership. Splitting the block mapping may allocate
// page tables, so acquire a fresh map before the first exit attempt.
static BOOLEAN install_payload(void)
{
    VOID *base = (VOID *)(UINTN)IMAGE_PA;
    CopyMem(base, payload.bytes, FILE_SIZE);
    ZeroMem((UINT8 *)base + FILE_SIZE, EFI_PAGE_SIZE - 8);
    WriteBackDataCacheRange(base, TEXT_SIZE);
    InvalidateInstructionCacheRange(base, TEXT_SIZE);
    return !EFI_ERROR(ArmSetMemoryAttributes(IMAGE_PA, TEXT_SIZE, EFI_MEMORY_RO,
                                             EFI_MEMORY_RO | EFI_MEMORY_XP));
}

static _Noreturn void enter_payload(void)
{
    __asm__ volatile("mov x0, %0\n"
                     "mov x1, xzr\n"
                     "mov x2, xzr\n"
                     "mov x3, xzr\n"
                     "mov x30, xzr\n"
                     "mov sp, %1\n"
                     "br %2"
                     :: "r"(ARGS_PA), "r"(STACK_TOP), "r"(payload_entry)
                     : "x0", "x1", "x2", "x3", "x30", "memory");
    __builtin_unreachable();
}
