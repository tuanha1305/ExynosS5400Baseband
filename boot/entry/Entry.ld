ENTRY(_start)
SECTIONS {
    . = 0;
    .text : { KEEP(*(.text.entry)) *(.text*) }
    .rodata : { *(.rodata*) }
    .unexpected : { *(.data*) *(.bss*) *(.got*) *(.init_array*) }
    ASSERT(SIZEOF(.unexpected) == 0, "unexpected mutable data or absolute pointers")
    .stack : {
        *(.vm_workspace)
        . = ALIGN(4096);
        FILL(0)
        . += 0x3fff;
        BYTE(0)
        image_end = .;
    }
    image_size = ABSOLUTE(image_end);
    ASSERT(_start == 0 && image_size <= 0x100000, "invalid diagnostic layout")
    /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) }
}
