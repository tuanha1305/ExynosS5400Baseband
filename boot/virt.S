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
    adr x9, stack_top
    mov sp, x9
    adr x9, vectors
    msr vbar_el1, x9
    isb
    adrp x0, args_blob
    b early

.balign 2048
vectors:
.rept 16
    b exception
    .balign 128
.endr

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
