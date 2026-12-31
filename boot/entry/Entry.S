// AArch64 Linux Image contract. Statically linked, relocatable, no fixed PA.
#include "Handoff.h"
.section .text.entry, "ax"
.global _start
_start:
    b run
    .long 0
    .quad 0
#ifdef STALLION_RELAY
    .quad GKI_OFFSET + GKI_SPAN
#else
    .quad image_size
#endif
    .quad 10
    .quad 0, 0, 0
#if defined(STALLION_ENTRY_SCREEN) || defined(STALLION_VM_SIGNAL) || defined(STALLION_RELAY_STOP) || defined(VM_EARLY_TOKEN) || defined(STALLION_PREFLIGHT)
    // QEMU force-raw only. Never present a test fixture as a Linux Image.
    .ascii "QEMU"
#else
    .ascii "ARM\x64"
#endif
    .long 0

run:
    msr daifset, #15
    mov x19, x0
    mrs x20, CurrentEL
    mov x21, #0x100
    mov x22, #-1
    cmp x20, #4
    b.eq el1
    cmp x20, #8
    b.ne parked
    mrs x4, sctlr_el2
    b check
el1:
    mrs x4, sctlr_el1
check:
    tbnz x4, #0, parked
#if defined(STALLION_RELAY) || defined(STALLION_PREFLIGHT)
    tbnz x4, #2, parked
#endif
    orr x4, x1, x2
    orr x4, x4, x3
    cbnz x4, parked
    cbz x0, parked
    tst x0, #7
    b.ne parked
    adr x5, _start
    tst x5, #0x1fffff
    b.ne parked
#ifdef STALLION_RELAY
    adrp x6, image_end
    add x6, x6, :lo12:image_end
#else
    adr x6, image_end
#endif
#if defined(STALLION_VM_CONTIGUOUS) || defined(STALLION_RELAY)
    // The contiguous review fixture includes the gap and the entire
    // kernel memory extent. Reject a colliding input before using SP.
    mov x8, #(GKI_OFFSET + GKI_SPAN)
    adds x8, x5, x8
    b.cs parked
#define IMAGE_LIMIT x8
#else
#define IMAGE_LIMIT x6
#endif
    // x0 is a bootloader-supplied, accessible FDT according to the ABI.
    adds x7, x0, #40
    b.cs parked
    cmp x7, x5
    b.ls header
    cmp x0, IMAGE_LIMIT
    b.lo parked
header:
    ldr w4, [x0]
    mov w7, #0x0dd0
    movk w7, #0xedfe, lsl #16
    cmp w4, w7
    b.ne parked
    ldr w1, [x0, #4]
    rev w1, w1
    cmp w1, #40
    b.lo parked
    cmp w1, #0x200, lsl #12
    b.hi parked
    adds x7, x0, x1
    b.cs parked
    cmp x7, x5
    b.ls inspect
    cmp x0, IMAGE_LIMIT
    b.lo parked
inspect:
#ifdef STALLION_PREFLIGHT
    // Clang AArch64 preserve_none ABI. No incoming SP or writable RAM.
    mov x20, x0
    mov w21, w1
    mov x22, x5
    mov x23, IMAGE_LIMIT
    bl preflight
    mov x19, x0
    mrs x20, CurrentEL
    mov x21, #0x101
    mov w22, w1
    cbnz w22, parked
    lsr x1, x1, #32
    adr x5, _start
    adrp x6, image_end
    add x6, x6, :lo12:image_end
#ifdef STALLION_RELAY
    mov x8, #(GKI_OFFSET + GKI_SPAN)
    add x8, x5, x8
#endif
#endif
    mov sp, x6
    mov x2, x5
    mov x3, IMAGE_LIMIT
    bl inspect_tree
    mov w21, w0
    mov x22, x1
#ifdef STALLION_RELAY
    adr x25, _start
    add x24, x25, #(GKI_OFFSET >> 12), lsl #12
    mov x0, x19
    mov x1, x20
    mov x2, x21
    mov x3, x22
    mov x4, x25
    bl relay_measure
    cbz x0, parked
    mov x23, x1
    mov x1, xzr
    mov x2, xzr
    mov x3, xzr
    mov x4, x24
    dsb sy
    isb
    // Only the exact QEMU virt root accepted by relay_measure can continue.
    cmp x21, #2
    b.ne review_stop
.global relay_ready
relay_ready:
#ifdef STALLION_RELAY_STOP
    // Private runtime replay has no executable path into the bundled GKI.
    b review_stop
#else
    br x4
#endif
.global review_stop
review_stop:
    wfe
    b review_stop
#elif defined(STALLION_VM_SIGNAL)
    // QEMU-only GKI test. The ordinary diagnostic parks here.
    mov x0, x20
    mov x1, x21
    mov x2, x22
    isb
    mrs x23, cntvct_el0
    mov x3, x23
    mov x4, x19
#ifdef VM_INITRD_BYTES
    // The pinned kernel starts one 2 MiB slot after the diagnostic.
    adr x24, _start
    add x24, x24, #(GKI_OFFSET >> 12), lsl #12
#else
    mov x24, #0x40200000
#endif
    mov x5, x24
    bl vm_signal
    cbz x0, parked
    mov x1, xzr
    mov x2, xzr
    mov x3, xzr
    mov x4, x24
    dsb sy
    isb
#ifdef STALLION_VM_REVIEW
    // Never execute a Pixel kernel with simulated Stallion resources.
.global review_stop
review_stop:
    wfe
    b review_stop
#else
    br x4
#endif
#endif
.global parked
parked:
#ifdef VM_EARLY_TOKEN
    b vm_early_record
#endif
    dsb sy
1:  wfe
    b 1b

#if defined(STALLION_RELAY) || (defined(STALLION_VM_SIGNAL) && defined(VM_INITRD_BYTES))
    // Writable storage travels with the QEMU diagnostic. Both guards are
    // checked at the first GKI instruction or the rejection breakpoint.
    .section .vm_workspace, "aw"
    .balign 4096
    .fill 4096, 1, 0xa5
    .global vm_tree
vm_tree:
#ifdef STALLION_RELAY
    .space RELAY_CAPACITY
#else
    .space 0xe0000
#endif
    .fill 4096, 1, 0xa5
#endif
