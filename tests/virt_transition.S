/* QEMU virt only. Stackless fixture in the VM's first GiB, outside Pixel RAM.
 * x0 = guest FDT, x1 = guest entry. No firmware, device registers or I/O.
 */
.text
.global _start
_start:
    msr daifset, #15
    mov x7, x1
    mrs x11, CurrentEL
    cmp x11, #4
    b.eq at_el1
    cmp x11, #8
    b.ne halt
    adr x5, vectors
    msr vbar_el2, x5
    mov x5, #(1 << 31)
    msr hcr_el2, x5
    mov x5, #3
    msr cnthctl_el2, x5
    msr cntvoff_el2, xzr
    adr x5, at_el1
    msr elr_el2, x5
    mov x5, #0x3c5
    msr spsr_el2, x5
    eret

at_el1:
    // Identity and upper aliases use the same 39-bit, 4 KiB granule table.
    mov x5, #0xff
    msr mair_el1, x5
    ldr x5, =0xb5193519
    msr tcr_el1, x5
    adr x5, table
    msr ttbr0_el1, x5
    msr ttbr1_el1, x5
    dsb sy
    isb
    tlbi vmalle1
    dsb sy
    isb
    mrs x5, sctlr_el1
    orr x5, x5, #1
    orr x5, x5, #4
    msr sctlr_el1, x5
    isb
    adr x6, identity
    adr x5, upper
    orr x5, x5, #0xffffff8000000000
    br x5
upper:
    adr x13, upper
    mrs x12, sctlr_el1
    at s1e1r, x13
    isb
    mrs x14, par_el1
    br x6
identity:
    // No data was stored with caches on. Return through the identity alias.
    bic x5, x12, #1
    bic x5, x5, #4
    dsb sy
    msr sctlr_el1, x5
    isb
    tlbi vmalle1
    dsb sy
    isb
    mrs x8, sctlr_el1
    msr daifset, #15
    mov x1, xzr
    mov x2, xzr
    mov x3, xzr
    cmp x11, #8
    b.ne direct
    hvc #0
halt:
    wfe
    b halt
direct:
    mrs x9, sctlr_el1
    b enter
from_el2:
    mrs x15, esr_el2
    mrs x9, sctlr_el2
enter:
    mrs x10, CurrentEL
    br x7
.ltorg

.balign 2048
vectors:
.rept 8
    b halt
    .balign 128
.endr
    b from_el2
    .balign 128
.rept 7
    b halt
    .balign 128
.endr
.balign 4096
table:
    .quad 0
    .quad 0x40000701
    .zero 4080
