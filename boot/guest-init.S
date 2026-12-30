// Minimal static PID 1 for the disposable QEMU mockfs guest.
// XNU 10063.141.1, bsd/kern/syscalls.master. No libc or dyld.
.text
.p2align 2
.globl _start, _done
_start:
    sub sp, sp, #32
    mov x16, #20                   // getpid()
    svc #0x80
    b.cs _failed
    mov x19, x0

    adr x0, Lpath
    mov x1, #0                     // O_RDONLY
    mov x2, #0
    mov x16, #5                    // open()
    svc #0x80
    b.cs _failed
    mov x20, x0

    mov x1, sp
    mov x2, #32
    mov x16, #3                    // read()
    svc #0x80
    b.cs _failed
    mov x21, x0

    mov x0, x20
    mov x16, #6                    // close()
    svc #0x80
    b.cs _failed
_done:
    b _done
_failed:
    b _failed
Lpath:
    .asciz "/probe.bin"
