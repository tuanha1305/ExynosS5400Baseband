// QEMU virt only. On reset, enter the GKI with a separate pristine virt tree.
// No diagnostic call, marker, MMIO, RAM writes or external storage.
.text
.global _start
_start:
    msr daifset, #15
    mov x0, #0x4b000000
    mov x1, xzr
    mov x2, xzr
    mov x3, xzr
    mov x4, #0x40200000
    br x4
