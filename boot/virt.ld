/* QEMU virt only. Match tools/handoff.py's window, with guard space. */
ENTRY(_start)
PHDRS {
    args PT_LOAD FLAGS(4);
    tree PT_LOAD FLAGS(4);
    code PT_LOAD FLAGS(5);
    data PT_LOAD FLAGS(6);
}
SECTIONS {
    . = 0x80010000;
    .args : { KEEP(*(.boot_args)) } :args
    . = 0x80020000;
    .adt : { KEEP(*(.boot_tree)) } :tree
    . = 0x80200000;
    .text : { KEEP(*(.start)) *(.text*) } :code
    . = ALIGN(4096);
    ro_start = .;
    .rodata : { *(.rodata*) } :code
    . = ALIGN(4096);
    rw_start = .;
    .data : { *(.data*) } :data
    .bss (NOLOAD) : {
        *(.bss*) *(COMMON)
        . = ALIGN(4096);
        stack_guard = .;
        . += 4096 + 0x8000;
        stack_top = .;
    } :data
    ASSERT(. <= 0x80400000, "probe exceeds reserved image")
    /DISCARD/ : { *(.comment) *(.eh_frame*) *(.note*) }
}
