ENTRY(_start)
SECTIONS
{
    . = 0x80201000;
    .text : { *(.text.start) *(.text*) *(.rodata*) . = ALIGN(4); }
    .data : { *(.data*) *(.bss*) }
    ASSERT(SIZEOF(.data) == 0, "payload must use the Mach-O data segment")
    ASSERT(_start == 0x80201000, "wrong ARM64 entry")
    /DISCARD/ : { *(.comment) *(.note*) *(.eh_frame*) }
}
