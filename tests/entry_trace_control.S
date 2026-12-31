// Synthetic QEMU-only negative control. Restore a byte outside the allowed
// stack before stopping so a final image comparison alone would miss it.
.section .text, "ax"
.global _start
_start:
    b inspect_tree
    .org 56
    .ascii "QEMU"
    .org 64
.global inspect_tree
inspect_tree:
    adr x5, sentinel
    mov w6, #0x44
    strb w6, [x5]
    strb wzr, [x5]
    dsb sy
.global parked
parked:
    wfe
    b parked
.global sentinel
sentinel:
    .byte 0
    .balign 4096
    .space 16384
.global image_end
image_end:
