#include <libfdt.h>
#include "Review.h"
#include "FdtSupport.h"

// The stack is inside the image. Nothing is allocated from the discovered RAM.
unsigned inspect_tree(const void *dt, size_t size)
{
    struct boot_fdt snapshot;
    return review_stallion(dt, size, &snapshot);
}
