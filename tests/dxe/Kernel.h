#pragma once
// QEMU only. Load a trusted local ARM64 XNU executable from the read-only disk.
#include <Library/ArmMmuLib.h>
#include <Library/CacheMaintenanceLib.h>
#include "BootVideo.h"

#define KERNEL_MAX (60 * 1024 * 1024)
#define META_SIZE 0x200000
#define KERNEL_VA 0xfffffff007004000ULL

const EFI_GRAPHICS_OUTPUT_PROTOCOL_MODE *ActiveScreenMode(void);

typedef struct {
    UINT32 cmd, size;
    CHAR8 name[16];
    UINT64 va, mem, off, bytes;
    UINT32 maximum, prot, sections, flags;
} KERNEL_SEGMENT;

typedef struct {
    UINT64 alias, args, entry;
    UINTN count;
    KERNEL_SEGMENT segments[32];
} KERNEL_PLAN;

_Static_assert(sizeof(KERNEL_SEGMENT) == 72, "segment_command_64");
static KERNEL_PLAN plan;
static UINT64 commands[4096];

static BOOLEAN kernel_plan(UINTN length, const UINT64 *args)
{
    const UINT32 *h = (const UINT32 *)commands;
    if (length < 32 || h[0] != 0xfeedfacf || h[1] != 0x100000c || h[2] || h[3] != 2 ||
        !h[4] || h[4] > 128 || h[5] > sizeof(commands) - 32 || h[5] > length - 32)
        return FALSE;
    UINTN cursor = 32, end = 32 + h[5];
    BOOLEAN header = FALSE;
    for (UINTN i = 0; i < h[4]; ++i) {
        if (end - cursor < 8) return FALSE;
        const UINT32 *cmd = (const VOID *)((const UINT8 *)commands + cursor);
        UINTN size = cmd[1];
        if (size < 8 || size % 8 || size > end - cursor) return FALSE;
        cursor += size;
        if (cmd[0] == 5) {
            if (size != 288 || cmd[2] != 6 || cmd[3] != 68 || plan.entry) return FALSE;
            UINT64 pc = ((const UINT64 *)cmd)[34];
            if (pc < args[1] || pc - args[1] >= plan.args - VIRT_WINDOW || pc % 4)
                return FALSE;
            plan.entry = pc - plan.alias;
        } else if (cmd[0] == 0x19) {
            const KERNEL_SEGMENT *s = (const VOID *)cmd;
            if (size < 72 || size != 72 + 80ULL * s->sections ||
                s->bytes > s->mem || s->off > length || s->bytes > length - s->off)
                return FALSE;
            if (!s->mem) continue;
            if (plan.count == ARRAY_SIZE(plan.segments) || s->va < args[1] + 0x4000 ||
                s->va - plan.alias >= plan.args || s->mem > plan.args - (s->va - plan.alias) ||
                ((s->va | s->mem) & EFI_PAGE_MASK) || s->maximum != s->prot ||
                (s->prot != 1 && s->prot != 3 && s->prot != 5))
                return FALSE;
            for (UINTN j = 0; j < plan.count; ++j) {
                const KERNEL_SEGMENT *t = &plan.segments[j];
                if (s->va < t->va + t->mem && t->va < s->va + s->mem) return FALSE;
                if (s->bytes && t->bytes && s->off < t->off + t->bytes &&
                    t->off < s->off + s->bytes) return FALSE;
            }
            if (s->va == KERNEL_VA && !s->off && s->bytes >= end && s->prot == 1)
                header = TRUE;
            plan.segments[plan.count++] = *s;
        }
    }
    if (cursor != end || !header) return FALSE;
    for (UINTN i = 0; i < plan.count; ++i) {
        const KERNEL_SEGMENT *s = &plan.segments[i];
        UINTN base = s->va - plan.alias;
        if (s->prot == 5 && plan.entry >= base && plan.entry + 4 <= base + s->bytes)
            return TRUE;
    }
    return FALSE;
}

static BOOLEAN read_at(EFI_FILE_PROTOCOL *file, UINT64 pos, VOID *data, UINTN size)
{
    if (!size) return TRUE;
    UINTN actual = size;
    return !EFI_ERROR(file->SetPosition(file, pos)) &&
           !EFI_ERROR(file->Read(file, &actual, data)) && actual == size;
}

static BOOLEAN install_kernel(EFI_FILE_PROTOCOL *file, EFI_FILE_PROTOCOL *meta)
{
    UINT64 args[0x480 / 8], length, meta_length;
    if (EFI_ERROR(file->SetPosition(file, MAX_UINT64)) || EFI_ERROR(file->GetPosition(file, &length)) ||
        length < 32 || length > KERNEL_MAX ||
        EFI_ERROR(meta->SetPosition(meta, MAX_UINT64)) || EFI_ERROR(meta->GetPosition(meta, &meta_length)) ||
        meta_length != META_SIZE || !read_at(meta, 0, args, sizeof(args)) ||
        !read_at(file, 0, commands, MIN(length, sizeof(commands))))
        return FALSE;
    if (args[1] == 0xfffffff007000000ULL) plan.args = 0x81400000;
    else if (args[1] == 0xfffffff004000000ULL) plan.args = 0x84800000;
    else return FALSE;
    plan.alias = args[1] - VIRT_WINDOW;
    if (args[0] != 0x20002 || args[2] != VIRT_WINDOW || args[3] != VIRT_WINDOW_SIZE ||
        args[4] != plan.args + META_SIZE || args[12] != plan.alias + plan.args + 0x10000 ||
        !(UINT32)args[13] || (UINT32)args[13] > 0xf0000 ||
        args[ARRAY_SIZE(args)-1] != VIRT_WINDOW_SIZE || !kernel_plan(length, args))
        return FALSE;
    // ARM64 boot_args.Video occupies six 64-bit fields at offset 40.
    // The disk cannot specify a physical console or override the active mode.
    for (UINTN i = 5; i < 11; ++i)
        if (args[i]) return FALSE;
    if (!read_at(meta, 0, (VOID *)plan.args, META_SIZE) ||
        CompareMem((VOID *)plan.args, args, sizeof(args)) ||
        !capture_boot_video(ActiveScreenMode(), (UINT64 *)plan.args + 5))
        return FALSE;
    serial("GOP boot video captured\n");
    for (UINTN i = 0; i < plan.count; ++i) {
        const KERNEL_SEGMENT *s = &plan.segments[i];
        UINTN base = s->va - plan.alias;
        if (!read_at(file, s->off, (VOID *)base, s->bytes)) return FALSE;
        ZeroMem((VOID *)(base + s->bytes), s->mem - s->bytes);
        // EFI never executes the kernel under its translation tables.
        if (s->prot != 3 && EFI_ERROR(ArmSetMemoryAttributes(base, s->mem,
                EFI_MEMORY_RO | EFI_MEMORY_XP, EFI_MEMORY_RO | EFI_MEMORY_XP)))
            return FALSE;
    }
    return TRUE;
}

static BOOLEAN load_kernel(EFI_SIMPLE_FILE_SYSTEM_PROTOCOL *fs)
{
    EFI_FILE_PROTOCOL *root, *file, *meta;
    UINTN el;
    __asm__ volatile("mrs %0, CurrentEL" : "=r"(el));
    if (el != 4 || EFI_ERROR(fs->OpenVolume(fs, &root))) return FALSE;
    BOOLEAN ok = FALSE;
    if (!EFI_ERROR(root->Open(root, &file, L"\\KERNEL.MAC", EFI_FILE_MODE_READ, 0))) {
        if (!EFI_ERROR(root->Open(root, &meta, L"\\HANDOFF.BIN", EFI_FILE_MODE_READ, 0))) {
            ok = install_kernel(file, meta);
            meta->Close(meta);
        }
        file->Close(file);
    }
    root->Close(root);
    return ok;
}

static _Noreturn void transfer(void)
{
    __asm__ volatile("msr daifset, #15" ::: "memory");
    if (!valid_map(&state)) stop("Invalid XNU handoff map\n");
    serial("Entering physical XNU at EL1\n");
    WriteBackInvalidateDataCacheRange((VOID *)(UINTN)VIRT_WINDOW, plan.args + META_SIZE - VIRT_WINDOW);
    // Everything below is register-only and runs from an identity mapping.
    __asm__ volatile("dsb sy\n"
                     "ic iallu\n"
                     "dsb sy\n"
                     "isb\n"
                     "mrs x4, sctlr_el1\n"
                     "bic x4, x4, #1\n"
                     "bic x4, x4, #4\n"
                     "bic x4, x4, #0x1000\n"
                     "mov x0, %0\n"
                     "mov x1, xzr\n"
                     "mov x2, xzr\n"
                     "mov x3, xzr\n"
                     "mov x30, xzr\n"
                     "mov sp, %1\n"
                     "msr sctlr_el1, x4\n"
                     "isb\n"
                     "tlbi vmalle1\n"
                     "dsb sy\n"
                     "isb\n"
                     "br %2"
                     :: "r"(plan.args), "r"(plan.args + META_SIZE), "r"(plan.entry)
                     : "x0", "x1", "x2", "x3", "x4", "x30", "memory");
    __builtin_unreachable();
}
