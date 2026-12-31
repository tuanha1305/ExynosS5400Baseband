#pragma once
// Pinned uncompressed GKI extents. The offset is a QEMU fixture choice.
#define GKI_OFFSET 0x200000
#ifdef STALLION_VM_CP4A
#ifndef STALLION_VM_SIGNAL
#error "CP4A GKI handoff is limited to QEMU fixtures"
#endif
#define GKI_SPAN 0x22c0000
#else
#define GKI_SPAN 0x22a0000
#endif

#ifndef __ASSEMBLER__
#include <stdint.h>
#include <stddef.h>

// Call only with independently verified readable inputs and owned storage.
int gki_header_matches(const void *kernel);
int bootconfig_valid(const void *initrd, size_t bytes);
int copy_marked_tree(const void *source, void *target, size_t capacity, const char *name);
#endif
