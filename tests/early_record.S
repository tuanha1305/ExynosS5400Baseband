// QEMU virt only. No stack, DT-derived output address, firmware calls or MMIO.
// The test reserves a fresh, guarded console zone in its disposable VM RAM.
#ifndef VM_EARLY_TOKEN
#error requires the early log test
#endif
#ifdef VM_PMSG
#define RECORD_SIZE 60
#else
#define RECORD_SIZE 41
#endif
.text
.global vm_early_record
vm_early_record:
    adr x9, _start
    mov x10, #0x44000000
    cmp x9, x10
    b.ne vm_early_stop
    mov w10, #0x4d56
    movk w10, #0x3145, lsl #16
    cmp x28, x10
    b.ne vm_early_stop
    cmp x20, #4
    b.eq 1f
    cmp x20, #8
    b.ne vm_early_stop
    mrs x10, sctlr_el2
    b 2f
1:  mrs x10, sctlr_el1
2:  tbnz x10, #0, vm_early_stop
    tbnz x10, #2, vm_early_stop
    mov x9, #0x5c000000
    ldur x10, [x9, #-8]
    ldr x11, =0xa5a5a5a5a5a5a5a5
    cmp x10, x11
    b.ne vm_early_stop
    add x10, x9, #0x400, lsl #12
    ldr x10, [x10]
    cmp x10, x11
    b.ne vm_early_stop
#ifdef VM_PMSG
    // The second 2 MiB of the virt fixture is independent of console.
    add x9, x9, #0x200, lsl #12
#endif
    // Refuse occupied or partially initialized persistent_ram_buffer headers.
    ldr x10, [x9]
    ldr w11, [x9, #8]
    orr x10, x10, x11
    cbnz x10, vm_early_stop
    adr x10, template
    add x11, x9, #12
    mov x12, #0
3:  ldrb w13, [x10, x12]
    strb w13, [x11, x12]
    add x12, x12, #1
    cmp x12, #RECORD_SIZE
    b.lo 3b
#ifdef VM_PMSG
    add x11, x11, #19
#endif
    lsr w13, w20, #2
    add w13, w13, #'0'
    strb w13, [x11, #26]
    adr x10, digits
    // EL, low board and layout bytes, then full 24-bit board finding.
    // The high bit in 0x100 distinguishes a refusal before any tree access.
.macro hex reg, shift, pos
    ubfx w13, \reg, #\shift, #4
    ldrb w13, [x10, x13]
    strb w13, [x11, #\pos]
.endm
    hex w21, 4, 28
    hex w21, 0, 29
    hex w22, 4, 31
    hex w22, 0, 32
    hex w21, 20, 34
    hex w21, 16, 35
    hex w21, 12, 36
    hex w21, 8, 37
    hex w21, 4, 38
    hex w21, 0, 39
    // Publish the signature last. The collector uses the normal GKI driver.
    str w12, [x9, #4]
    str w12, [x9, #8]
    dsb sy
    mov w10, #0x4244
    movk w10, #0x4347, lsl #16
    str w10, [x9]
.global vm_early_stop
vm_early_stop:
    dsb sy
4:  wfe
    b 4b

digits:
    .ascii "0123456789abcdef"
template:
#ifdef VM_PMSG
    // Packed liblog pmsg + log headers. Synthetic identity and time are zero.
    .byte 'l'
    .short RECORD_SIZE, 0, 0
    .byte 0
    .short 0
    .long 0, 0
    .byte 4
    .asciz "UXNU-VME"
    .ascii "uvm-" VM_EARLY_TOKEN "-0-00-00-000000\0"
#else
    .ascii "UXNU-VME uvm-" VM_EARLY_TOKEN "-0-00-00-000000\n"
#endif
.set RECORD_BYTES, . - template
.if RECORD_BYTES != RECORD_SIZE
.error "wrong early record size"
.endif
