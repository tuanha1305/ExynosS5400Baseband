#pragma once
// CP3A.261005.005 uncompressed Image. Offset is a fixture layout choice.
#define GKI_OFFSET 0x200000
#define GKI_SPAN 0x22a0000

#ifndef __ASSEMBLER__
#include <stdint.h>
#include <stddef.h>

// Call only with independently verified readable inputs and owned storage.
int gki_header_matches(const void *kernel);
int bootconfig_valid(const void *initrd, size_t bytes);
int copy_marked_tree(const void *source, void *target, size_t capacity, const char *name);
#endif
