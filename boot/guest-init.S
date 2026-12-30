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
#ifdef STALLION_APFS
    mov x22, sp                   // preserve the mockfs readback
    sub sp, sp, #4, lsl #12
    adr x0, Ldev
    mov x1, #0
    mov x2, #0
    mov x16, #5                    // open("/dev", O_RDONLY)
    svc #0x80
    b.cs _failed
    mov x23, x0
    mov x1, sp
    mov x2, #16368
    add x3, sp, #4, lsl #12
    sub x3, x3, #8
    mov x16, #344                  // getdirentries64()
    svc #0x80
    b.cs _failed
    mov x25, x0
    mov x0, x23
    mov x16, #6
    svc #0x80
    b.cs _failed
.globl _discovered
_discovered:
    add sp, sp, #3, lsl #12
#ifndef STALLION_BOOT_DATA
    adr x0, Lmountpoint
    mov x1, #0755
    mov x16, #136                 // mkdir()
    svc #0x80
    b.cs _failed

    // The 21H461 mount_apfs data ABI from UniXNU native-apfs-mount.inc.
    mov x8, #0x150
1:  sub x8, x8, #16
    add x9, sp, x8
    stp xzr, xzr, [x9]
    cbnz x8, 1b
    adr x8, Ldevice
    mov x9, #1
    stp x8, x9, [sp]              // fspec, MNT_RDONLY
    strh w9, [sp, #16]            // ordinary data volume
    mov w8, #99
    str w8, [sp, #0x144]
    str w8, [sp, #0x148]
    adr x0, Ltype
    adr x1, Lmountpoint
    mov x2, #1
    mov x3, sp
    mov x16, #167                 // mount()
    svc #0x80
    b.cs _failed

#endif
    adr x0, Lmountpoint
    mov x1, sp
    mov x16, #345                 // statfs64()
    svc #0x80
    b.cs _failed
    adr x0, Lmountpoint
    mov x1, #0
    mov x2, #0
    mov x16, #5
    svc #0x80
    b.cs _failed
    mov x23, x0
    add x1, sp, #3072
    mov x2, #1024
    add x3, sp, #3064
    mov x16, #344                 // getdirentries64()
    svc #0x80
    b.cs _failed
    mov x24, x0
    mov x0, x23
    mov x16, #6
    svc #0x80
    b.cs _failed
#ifdef STALLION_APFS_FILE
    // Keep the statfs and directory page above a three-page read buffer.
    mov x26, sp
    sub sp, sp, #3, lsl #12
    adr x0, Lfile
    mov x1, #0
    mov x2, #0
    mov x16, #5
    svc #0x80
    b.cs _failed
    mov x23, x0
    mov x1, sp
    mov x2, #8193
    mov x16, #3
    svc #0x80
    b.cs _failed
    mov x27, x0
    mov x0, x23
    add x1, sp, #2, lsl #12
    add x1, x1, #1
    mov x2, #1                    // expect EOF
    mov x16, #3
    svc #0x80
    b.cs _failed
    mov x28, x0
    mov x0, x23
    mov x16, #6
    svc #0x80
    b.cs _failed
#endif
#endif
_done:
    b _done
_failed:
    b _failed
Lpath:
    .asciz "/probe.bin"
#ifdef STALLION_APFS
Ldev:
    .asciz "/dev"
#ifndef STALLION_BOOT_DATA
Ltype:
    .asciz "apfs"
Ldevice:
    .asciz "/dev/disk1s1"
#endif
Lmountpoint:
    .asciz "/dev/stallion"
#ifdef STALLION_APFS_FILE
Lfile:
#ifdef STALLION_SYSTEM_DATA
    .asciz "/dev/stallion/System/Library/CoreServices/SystemVersion.plist"
#else
    .asciz "/dev/stallion/stallion.bin"
#endif
#endif
#endif
