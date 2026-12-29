/* Single CPU EL1 entry for QEMU virt. */
.section .boot_args,"a"
.global args_blob
args_blob:
.incbin "args.bin"

.section .boot_tree,"a"
.global tree_blob
tree_blob:
.incbin "stallion.adt"
.global tree_end
tree_end:

.section .start,"ax"
.global _start
_start:
    msr daifset, #15
    msr spsel, #1
    adr x9, stack_top
    mov sp, x9
    adr x9, vectors
    msr vbar_el1, x9
    isb
    adrp x0, args_blob
    b early

.balign 2048
vectors:
.rept 5
    b exception
    .balign 128
.endr
    b local_irq
    .balign 128
.rept 10
    b exception
    .balign 128
.endr

// Current EL with SP_EL1. Every C unit uses -mgeneral-regs-only.
local_irq:
    sub sp, sp, #256
    stp x0, x1, [sp, #0]
    stp x2, x3, [sp, #16]
    stp x4, x5, [sp, #32]
    stp x6, x7, [sp, #48]
    stp x8, x9, [sp, #64]
    stp x10, x11, [sp, #80]
    stp x12, x13, [sp, #96]
    stp x14, x15, [sp, #112]
    stp x16, x17, [sp, #128]
    stp x18, x19, [sp, #144]
    stp x20, x21, [sp, #160]
    stp x22, x23, [sp, #176]
    stp x24, x25, [sp, #192]
    stp x26, x27, [sp, #208]
    stp x28, x29, [sp, #224]
    str x30, [sp, #240]
    bl service_irq
    ldr x30, [sp, #240]
    ldp x28, x29, [sp, #224]
    ldp x26, x27, [sp, #208]
    ldp x24, x25, [sp, #192]
    ldp x22, x23, [sp, #176]
    ldp x20, x21, [sp, #160]
    ldp x18, x19, [sp, #144]
    ldp x16, x17, [sp, #128]
    ldp x14, x15, [sp, #112]
    ldp x12, x13, [sp, #96]
    ldp x10, x11, [sp, #80]
    ldp x8, x9, [sp, #64]
    ldp x6, x7, [sp, #48]
    ldp x4, x5, [sp, #32]
    ldp x2, x3, [sp, #16]
    ldp x0, x1, [sp, #0]
    add sp, sp, #256
    eret

.global enter_high
enter_high:
    // x0 = virtual boot_args, x1 = virtual minus physical base.
    adr x9, vectors
    add x9, x9, x1
    msr vbar_el1, x9
    isb
    adr x9, stack_top
    add sp, x9, x1
    adr x9, late
    add x9, x9, x1
    br x9
